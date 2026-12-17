"""SmartExcel 连接器 — 确定性 Excel 文件读取器。

读取策略：
- 页面加载：轻量 pandas 解析（nrows=3），秒级返回列名
- schema refresh：确定性读取 sheet/列信息并持久化
- 语义判断：由 Harness Agent 基于 Skill 和工具结果完成
"""
import os
import pandas as pd
import threading
import zipfile
from math import ceil
from typing import BinaryIO, Dict, List, Any, Optional

from services.connectors.base import BaseConnector
from services.file_source_contract import build_excel_source_ref, is_legacy_excel_file
from services.field_type_contract import analyze_field_type
from app.log_config import get_logger

logger = get_logger(__name__)
MAX_EAGER_DIMENSION_SCAN_BYTES = 20 * 1024 * 1024
_OPENPYXL_DIMENSION_LOCK = threading.Lock()


def _large_file_threshold_bytes() -> int:
    try:
        from app.config import settings

        configured = getattr(settings, "EXCEL_LARGE_FILE_BYTES", MAX_EAGER_DIMENSION_SCAN_BYTES)
    except Exception:  # pragma: no cover - defensive import fallback
        configured = MAX_EAGER_DIMENSION_SCAN_BYTES
    try:
        return max(1, int(configured))
    except (TypeError, ValueError):
        return MAX_EAGER_DIMENSION_SCAN_BYTES


def xlsx_requires_streaming_reader(file_path: str) -> bool:
    """Return whether workbook loading must avoid eager worksheet scans.

    0 字节/损坏的 xlsx 是 Agent 中间产物常见形态；这里返回 False，由调用方按坏文件
    显式处理，不能让 shell 的 workspace guard 因一个坏文件整体失败。
    """
    try:
        if os.path.getsize(file_path) <= 0:
            return False
        threshold = _large_file_threshold_bytes()
        if os.path.getsize(file_path) >= threshold:
            return True

        with zipfile.ZipFile(file_path, "r") as workbook:
            worksheets = [
                entry
                for entry in workbook.infolist()
                if entry.filename.startswith("xl/worksheets/")
                and entry.filename.endswith(".xml")
            ]
            if sum(entry.file_size for entry in worksheets) >= threshold:
                return True
        return False
    except (OSError, ValueError, zipfile.BadZipFile):
        return False


def load_streaming_xlsx_workbook(
    file_path: str, *, data_only: bool = True, file_handle: Optional[BinaryIO] = None,
):
    """Open a read-only workbook; callers that stop mid-sheet can own the file handle."""
    import openpyxl

    if not xlsx_requires_streaming_reader(file_path):
        return openpyxl.load_workbook(file_handle or file_path, read_only=True, data_only=data_only)

    from openpyxl.worksheet._read_only import ReadOnlyWorksheet

    # openpyxl scans sheet XML until it finds <dimension>. Some generators omit
    # that tag, which turns load_workbook itself into a full 1.4GB XML scan.
    # Unknown dimensions are valid in read-only mode; iter_rows stops at EOF.
    with _OPENPYXL_DIMENSION_LOCK:
        original_get_size = ReadOnlyWorksheet._get_size
        ReadOnlyWorksheet._get_size = lambda self: None
        try:
            return openpyxl.load_workbook(file_handle or file_path, read_only=True, data_only=data_only)
        finally:
            ReadOnlyWorksheet._get_size = original_get_size


class SmartExcelConnector(BaseConnector):
    """轻量即时 Excel 连接器。

    fetch_schemas()：快速返回（只读列名 + 启发式类型推断）。
    """

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self._file_path: Optional[str] = config.get("file_path")
        # 解析相对路径：file_path 相对于 FILE_STORAGE_PATH 存储
        if self._file_path and not os.path.isabs(self._file_path):
            from pathlib import Path as _Path
            from app.config import settings as _settings
            storage_dir = getattr(_settings, 'FILE_STORAGE_PATH', './storage')
            self._file_path = str(_Path(storage_dir) / self._file_path)
        self._manual_header: Optional[int] = config.get("header_row")
        self._dfs: Dict[str, pd.DataFrame] = {}
        self._raw_sheet_info: Dict[str, dict] = {}  # lightweight sheet metadata
        self._openpyxl_wb = None
        self._legacy_excel_file = self._is_legacy_excel_file(self._file_path)
        self._streaming_xlsx_required: Optional[bool] = None

    def _requires_streaming_xlsx(self) -> bool:
        if self._legacy_excel_file or not self._file_path:
            return False
        if self._streaming_xlsx_required is None:
            self._streaming_xlsx_required = xlsx_requires_streaming_reader(self._file_path)
        return self._streaming_xlsx_required

    async def connect(self) -> bool:
        try:
            if self._file_path:
                await self._ensure_parsed()
                return len(self._dfs) > 0
            return False
        except Exception as e:
            logger.error(f"Excel connect failed: {e}")
            return False

    # ── 轻量解析 ────────────────────────────────────────────────

    async def _ensure_parsed(self):
        """极轻量：只读每个 sheet 的前 3 行，获取列名。0.1-0.5s 完成。"""
        if self._dfs:
            return
        if not self._file_path:
            return

        if self._requires_streaming_xlsx():
            self._parse_large_xlsx_samples()
            return

        xl = pd.ExcelFile(self._file_path)
        try:
            sheet_rows = {}
            if self._legacy_excel_file:
                for name in xl.sheet_names:
                    try:
                        sheet_rows[name] = len(xl.parse(name, header=None))
                    except Exception:
                        sheet_rows[name] = 0
            else:
                # A dimensionless worksheet requires a full XML scan to derive
                # max_row. Avoid that scan for large files; the import iterator
                # will count rows while streaming them exactly once.
                eager_dimensions = not self._requires_streaming_xlsx()
                try:
                    import openpyxl
                    wb = openpyxl.load_workbook(self._file_path, read_only=True, data_only=True)
                    for name in xl.sheet_names:
                        try:
                            sheet_rows[name], _ = self._worksheet_size(
                                wb[name], force=eager_dimensions
                            )
                        except Exception:
                            sheet_rows[name] = 0
                    wb.close()
                except Exception:
                    sheet_rows = {}

            for sheet_name in xl.sheet_names:
                try:
                    df = xl.parse(sheet_name, nrows=3)
                    self._dfs[sheet_name] = df
                    self._raw_sheet_info[sheet_name] = {
                        "rows": sheet_rows.get(sheet_name, 0),
                        "cols": len(df.columns),
                    }
                except Exception:
                    self._dfs[sheet_name] = pd.DataFrame()
        finally:
            xl.close()

    def _parse_large_xlsx_samples(self) -> None:
        """Read only the header and three sample rows from a large workbook."""
        workbook = load_streaming_xlsx_workbook(self._file_path, data_only=True)
        try:
            for worksheet in workbook.worksheets:
                sample_rows = list(
                    worksheet.iter_rows(
                        min_row=1,
                        max_row=4,
                        values_only=True,
                    )
                )
                if not sample_rows:
                    self._dfs[worksheet.title] = pd.DataFrame()
                    self._raw_sheet_info[worksheet.title] = {"rows": 0, "cols": 0}
                    continue

                sample_rows = self._rectangular_rows(sample_rows)
                headers: list[str] = []
                seen: dict[str, int] = {}
                for index, value in enumerate(sample_rows[0]):
                    name = str(value).strip() if value is not None else f"col_{index + 1}"
                    name = name or f"col_{index + 1}"
                    duplicate_index = seen.get(name, 0)
                    seen[name] = duplicate_index + 1
                    headers.append(name if duplicate_index == 0 else f"{name}.{duplicate_index}")

                frame = pd.DataFrame(sample_rows[1:], columns=headers)
                rows, _ = self._worksheet_size(worksheet, force=False)
                self._dfs[worksheet.title] = frame
                self._raw_sheet_info[worksheet.title] = {
                    "rows": rows,
                    "cols": len(headers),
                }
        finally:
            workbook.close()

    # 移除旧的 _get_sheet_rows 方法（不再需要）

    # ── Schema 输出（快速轻量）───────────────────────────────────

    async def fetch_schemas(self) -> List[Dict[str, Any]]:
        """快速返回 schema，只做轻量列名提取和启发式类型推断。"""
        await self._ensure_parsed()

        schemas = []
        for sheet_name, df in self._dfs.items():
            info = self._raw_sheet_info.get(sheet_name, {})
            header_row = self._manual_header if self._manual_header is not None and self._manual_header > 0 else 1
            data_start_row = header_row + 1
            display_values: List[Any] = []
            if self._manual_header is None:
                # Keep the lightweight connector's schema contract aligned
                # with the bounded source-layout detector used by refresh.
                # Import lazily to avoid a module-level connector cycle.
                try:
                    from services.data_access_schema_refresh import detect_excel_header_layout

                    first_row, first_samples = self._physical_sheet_sample(
                        sheet_name,
                        header_row=1,
                        limit=19,
                    )
                    sampled_rows = [first_row, *first_samples] if first_row else []
                    detected_header, detected_data_start, detected_display = detect_excel_header_layout(
                        sampled_rows
                    )
                    header_row = detected_header
                    data_start_row = detected_data_start
                    # 三行表头（字段名+类型+中文注释）的中文注释行：用于字段 comment/显示名，
                    # 不能丢弃，否则 connector 返回的 comment 空、与 refresh 口径不一致。
                    display_values = (
                        list(sampled_rows[detected_display - 1])
                        if detected_display and detected_display - 1 < len(sampled_rows)
                        else []
                    )
                except Exception as exc:  # pragma: no cover - defensive connector fallback
                    logger.debug(
                        "Excel header auto-detection unavailable for %s: %s",
                        sheet_name,
                        exc,
                    )
            raw_header_values, sample_rows = self._physical_sheet_sample(
                sheet_name,
                header_row=header_row,
            )
            if not raw_header_values:
                raw_header_values = [
                    None if str(column).strip().startswith("Unnamed") else column
                    for column in df.columns
                ]
            if not sample_rows and not df.empty:
                sample_rows = self._rectangular_rows(df.values.tolist())
            header_names = self._unique_header_names(raw_header_values)
            columns = []
            for column_index, name in enumerate(header_names):
                values = [
                    self._normalize_cell(row[column_index])
                    for row in sample_rows
                    if column_index < len(row)
                ]
                # Excel has no database-style column declaration. The field
                # type is inferred from values and later Agent semantics.
                type_evidence = analyze_field_type(values, source_kind="excel")
                display_name = (
                    self._normalize_cell(display_values[column_index])
                    if column_index < len(display_values)
                    else ""
                )
                columns.append({
                    "name": name,
                    "type": type_evidence["recommended_type"],
                    "data_type": type_evidence["recommended_type"],
                    "type_evidence": type_evidence,
                    "type_validation_status": type_evidence["status"],
                    "comment": str(display_name or "").strip(),
                    "nullable": True,
                    "primary_key": False,
                    "source_ref": build_excel_source_ref(
                        sheet_name=sheet_name,
                        header_row=header_row,
                        data_start_row=data_start_row,
                        column_index=column_index + 1,
                        original_name=raw_header_values[column_index],
                        physical_column_count=len(header_names),
                    ),
                })
            schemas.append({
                "table_name": sheet_name,
                "comment": f"Excel sheet ({info.get('rows', 0)} rows, {len(columns)} columns)",
                "columns": columns or [{"name": "col_0", "type": "string", "comment": "", "nullable": True, "primary_key": False}],
                "foreign_keys": [],
                "row_count": info.get("rows", len(df)),
            })
        return schemas

    def _physical_sheet_sample(
        self,
        sheet_name: str,
        *,
        header_row: int,
        limit: int = 64,
    ) -> tuple[List[Any], List[List[Any]]]:
        """Read one sheet's header and bounded samples in a single pass."""
        if not self._file_path or header_row <= 0:
            return [], []
        if self._legacy_excel_file:
            raw_df = pd.read_excel(
                self._file_path,
                sheet_name=sheet_name,
                header=None,
                nrows=header_row + limit,
                dtype=object,
            )
            if len(raw_df) < header_row:
                return [], []
            rows = self._rectangular_rows(raw_df.values.tolist())
            return rows[header_row - 1], rows[header_row:header_row + limit]

        workbook = self._get_or_create_workbook()
        if workbook is None:
            return [], []
        try:
            worksheet = workbook[sheet_name]
        except KeyError:
            return [], []
        rows = self._rectangular_rows(
            list(
                worksheet.iter_rows(
                    min_row=header_row,
                    max_row=header_row + limit,
                    values_only=True,
                )
            )
        )
        if not rows:
            return [], []
        return rows[0], rows[1:]

    @staticmethod
    def _rectangular_rows(rows: List[Any]) -> List[List[Any]]:
        normalized = [list(row or []) for row in rows]
        width = max((len(row) for row in normalized), default=0)
        if width == 0:
            return normalized
        return [row + [None] * (width - len(row)) for row in normalized]

    async def fetch_schema(self, table_name: str) -> Optional[Dict[str, Any]]:
        schemas = await self.fetch_schemas()
        for s in schemas:
            if s["table_name"] == table_name:
                return s
        return schemas[0] if schemas else None

    def _get_or_create_workbook(self):
        """懒加载 openpyxl workbook，所有 sheet 共享同一个对象。"""
        if self._legacy_excel_file:
            raise ValueError("legacy .xls files must be read through pandas/xlrd")
        if self._openpyxl_wb is None and self._file_path:
            self._openpyxl_wb = load_streaming_xlsx_workbook(self._file_path, data_only=True)
        return self._openpyxl_wb

    @staticmethod
    def _worksheet_size(worksheet, *, force: bool = True) -> tuple[int, int]:
        """Return reliable dimensions for read-only sheets without dimension metadata."""
        max_row = worksheet.max_row or 0
        max_col = worksheet.max_column or 0
        if (max_row and max_col) or not force:
            return max_row, max_col

        try:
            worksheet.calculate_dimension(force=True)
        except TypeError:
            worksheet.calculate_dimension()
        return worksheet.max_row or 0, worksheet.max_column or 0

    def _physical_header_values(self, sheet_name: str, *, header_row: int) -> List[Any]:
        if not self._file_path or header_row <= 0:
            return []
        if self._legacy_excel_file:
            raw_df = pd.read_excel(
                self._file_path,
                sheet_name=sheet_name,
                header=None,
                nrows=header_row,
            )
            if len(raw_df) < header_row:
                return []
            return [
                None if value is None or pd.isna(value) else value
                for value in raw_df.iloc[header_row - 1].tolist()
            ]
        wb = self._get_or_create_workbook()
        if wb is None:
            return []
        try:
            ws = wb[sheet_name]
        except KeyError:
            return []
        for values in ws.iter_rows(
            min_row=header_row,
            max_row=header_row,
            values_only=True,
        ):
            return list(values)
        return []

    def _physical_column_sample_values(
        self,
        sheet_name: str,
        *,
        header_row: int,
        column_index: int,
        limit: int = 64,
    ) -> List[Any]:
        """Read bounded physical cell values without pandas dtype coercion."""
        if not self._file_path or column_index <= 0:
            return []
        if self._legacy_excel_file:
            raw_df = pd.read_excel(
                self._file_path,
                sheet_name=sheet_name,
                header=None,
                dtype=object,
            )
            start = max(0, int(header_row or 1))
            if column_index > len(raw_df.columns):
                return []
            return [
                self._normalize_cell(value)
                for value in raw_df.iloc[start:start + limit, column_index - 1].tolist()
            ]

        workbook = self._get_or_create_workbook()
        if workbook is None:
            return []
        try:
            worksheet = workbook[sheet_name]
        except KeyError:
            return []
        values: List[Any] = []
        for row in worksheet.iter_rows(
            min_row=max(1, int(header_row or 1) + 1),
            min_col=column_index,
            max_col=column_index,
            values_only=True,
        ):
            values.append(self._normalize_cell(row[0] if row else None))
            if len(values) >= limit:
                break
        return values

    @staticmethod
    def _unique_header_names(values) -> List[str]:
        names: List[str] = []
        seen: set[str] = set()
        for index, value in enumerate(values):
            base = str(value).strip() if value is not None and str(value).strip() else f"col_{index + 1}"
            name = base if base not in seen else f"{base}__col_{index + 1}"
            while name in seen:
                name = f"{name}_{index + 1}"
            seen.add(name)
            names.append(name)
        return names

    @staticmethod
    def _is_legacy_excel_file(file_path: Optional[str]) -> bool:
        return is_legacy_excel_file(file_path)

    @staticmethod
    def _normalize_cell(value: Any) -> Any:
        if value is None:
            return None
        try:
            if pd.isna(value):
                return None
        except Exception:
            pass
        if isinstance(value, (float, int, str, bool)):
            return value
        return str(value)

    def _read_legacy_excel_rows(
        self,
        table_name: str,
        *,
        header_row: int = 0,
        skiprows: int = 0,
        skip_columns: list = None,
        limit: int | None = None,
        offset: int = 0,
        batch_size: int | None = None,
    ):
        """Read old binary .xls files through pandas/xlrd.

        openpyxl deliberately does not support .xls. The platform still accepts
        .xls uploads, so datasource row persistence must use the xlrd-backed
        pandas path for this format.
        """
        if not self._file_path:
            return []
        raw_df = pd.read_excel(self._file_path, sheet_name=table_name, header=None)
        if raw_df.empty:
            return []

        hdr_row_num = header_row if header_row is not None and header_row > 0 and len(raw_df) >= header_row else 1
        raw_header_values = [
            None if value is None or pd.isna(value) else value
            for value in raw_df.iloc[hdr_row_num - 1].tolist()
        ]
        header_values = self._unique_header_names(raw_header_values)

        skip_set = set(skip_columns) if skip_columns else set()
        data_start = max(int(skiprows or 0) + 1, int(hdr_row_num or 1) + 1)
        start_index = max(0, data_start - 1 + int(offset or 0))
        end_index = None if limit is None else start_index + int(limit)
        data_df = raw_df.iloc[start_index:end_index]
        active_indexes = [index for index in range(len(header_values)) if index not in skip_set]

        def build_row(values):
            row = {}
            for column_index in active_indexes:
                col_name = header_values[column_index] if column_index < len(header_values) else f"col_{column_index + 1}"
                value = values[column_index] if column_index < len(values) else None
                row[col_name] = self._normalize_cell(value)
            return row

        if not batch_size:
            return [build_row(values) for values in data_df.values.tolist()]

        batches = []
        for batch_index in range(max(1, ceil(len(data_df) / batch_size))):
            start = batch_index * batch_size
            batch_df = data_df.iloc[start:start + batch_size]
            batch = [build_row(values) for values in batch_df.values.tolist()]
            if batch:
                batches.append(batch)
        return batches

    # ── Data preview ────────────────────────────────────────────

    async def preview_data(self, table_name: str, limit: int = 100, offset: int = 0, header_row: int = 0, skiprows: int = 0, skip_columns: list = None) -> List[Dict[str, Any]]:
        """预览数据（分页），使用 iter_rows 避免 O(n) cell 访问。"""
        if not self._file_path:
            return []
        if self._legacy_excel_file:
            return self._read_legacy_excel_rows(
                table_name,
                header_row=header_row,
                skiprows=skiprows,
                skip_columns=skip_columns,
                limit=limit,
                offset=offset,
            )
        wb = self._get_or_create_workbook()
        if wb is None:
            return []
        try:
            ws = wb[table_name]
        except KeyError:
            return []
        force_dimensions = not self._requires_streaming_xlsx()
        max_row, max_col = self._worksheet_size(ws, force=force_dimensions)
        # 表头行：header_row 已经是 1-indexed 行号（AI 解析结果）
        hdr_row_num = header_row if (header_row is not None and header_row > 0 and (not max_row or max_row >= header_row)) else 1
        raw_header_values = []
        for hdr in ws.iter_rows(min_row=hdr_row_num, max_row=hdr_row_num, values_only=True):
            for val in hdr:
                raw_header_values.append(val)
        if not raw_header_values:
            return []
        header_values = self._unique_header_names(raw_header_values)
        max_col = max_col or len(header_values)
        # 应用 skip_columns 过滤（AI 分析标识的需跳过列）
        skip_set = set(skip_columns) if skip_columns else set()
        active_indexes = [index for index in range(len(header_values)) if index not in skip_set]
        # 数据行。skiprows 表示跳过前 N 行；header_row 是 1-indexed 表头行。
        data_start = max(int(skiprows or 0) + 1, int(hdr_row_num or 1) + 1)
        read_start = data_start + offset
        read_end = max_row or None
        if limit is not None:
            requested_end = read_start + limit - 1
            read_end = min(requested_end, max_row) if max_row else requested_end
        rows = []
        for row_vals in ws.iter_rows(min_row=read_start, max_row=read_end, max_col=max_col, values_only=True):
            row = {}
            for ci in active_indexes:
                val = row_vals[ci] if ci < len(row_vals) else None
                col_name = header_values[ci]
                if val is None:
                    row[col_name] = None
                elif isinstance(val, (float, int, str, bool)):
                    row[col_name] = val
                else:
                    row[col_name] = str(val)
            rows.append(row)
        return rows

    def iter_all_rows(self, table_name: str, header_row: int = 0, skiprows: int = 0, skip_columns: list = None):
        """批量读取所有数据行（生成器），供数据导入使用。"""
        if not self._file_path:
            return
        if self._legacy_excel_file:
            for batch in self._read_legacy_excel_rows(
                table_name,
                header_row=header_row,
                skiprows=skiprows,
                skip_columns=skip_columns,
                batch_size=500,
            ):
                yield batch
            return
        wb = self._get_or_create_workbook()
        if wb is None:
            return
        try:
            ws = wb[table_name]
        except KeyError:
            return
        force_dimensions = not self._requires_streaming_xlsx()
        max_row, max_col = self._worksheet_size(ws, force=force_dimensions)
        # 读取表头：header_row 已经是 1-indexed 行号（AI 解析结果）
        hdr_row_num = header_row if (header_row is not None and header_row > 0 and (not max_row or max_row >= header_row)) else 1
        raw_header_values = []
        for hdr in ws.iter_rows(min_row=hdr_row_num, max_row=hdr_row_num, values_only=True):
            for val in hdr:
                raw_header_values.append(val)
        if not raw_header_values:
            return
        header_values = self._unique_header_names(raw_header_values)
        max_col = max_col or len(header_values)
        # 应用 skip_columns 过滤（AI 分析标识的需跳过列）
        skip_set = set(skip_columns) if skip_columns else set()
        active_indexes = [index for index in range(len(header_values)) if index not in skip_set]
        # 数据行：生成器 yield 批量行。skiprows 表示跳过前 N 行；header_row 是 1-indexed 表头行。
        data_start = max(int(skiprows or 0) + 1, int(hdr_row_num or 1) + 1)
        batch = []
        for row_vals in ws.iter_rows(min_row=data_start, max_row=max_row or None, max_col=max_col, values_only=True):
            row = {}
            for ci in active_indexes:
                val = row_vals[ci] if ci < len(row_vals) else None
                col_name = header_values[ci]
                if val is None:
                    row[col_name] = None
                elif isinstance(val, (float, int, str, bool)):
                    row[col_name] = val
                else:
                    row[col_name] = str(val)
            batch.append(row)
            if len(batch) >= 500:
                yield batch
                batch = []
        if batch:
            yield batch

    def iter_all_rows_physical(self, table_name: str, header_row: int = 0, skiprows: int = 0):
        """Yield complete row values without header-key conversion or column filtering."""
        if not self._file_path:
            return
        if self._legacy_excel_file:
            raw_df = pd.read_excel(self._file_path, sheet_name=table_name, header=None)
            if raw_df.empty:
                return
            hdr_row_num = header_row if header_row is not None and header_row > 0 and len(raw_df) >= header_row else 1
            data_start = max(int(skiprows or 0) + 1, int(hdr_row_num or 1) + 1)
            batch = []
            for values in raw_df.iloc[max(0, data_start - 1):].values.tolist():
                batch.append([self._normalize_cell(value) for value in values])
                if len(batch) >= 500:
                    yield batch
                    batch = []
            if batch:
                yield batch
            return

        wb = self._get_or_create_workbook()
        if wb is None:
            return
        try:
            ws = wb[table_name]
        except KeyError:
            return
        force_dimensions = not self._requires_streaming_xlsx()
        max_row, max_col = self._worksheet_size(ws, force=force_dimensions)
        hdr_row_num = header_row if header_row is not None and header_row > 0 and (not max_row or max_row >= header_row) else 1
        if not max_col:
            max_col = len(self._physical_header_values(table_name, header_row=hdr_row_num))
        if max_col <= 0:
            return
        data_start = max(int(skiprows or 0) + 1, int(hdr_row_num or 1) + 1)
        batch = []
        # ⚠️ openpyxl **只读流式读取**会在"混型单元格"上直接抛异常：真机 410 的
        # `dds_mkt_oper_record_info` 有个单元格样式/维度像数值、值却是字符串
        # `2150083474AGJ1583627`，descriptor 层 `float()` 失败 →
        # `ValueError: could not convert string to float`。原实现让这个异常一路冒到
        # `_import_datasource_rows`，**整个数据源 0 行入库**（而接入任务仍报完成）。
        # 这里按行分块读取：块内失败就逐行重试，只牺牲坏行（占位保留行序），其余行照常入库。
        cursor = data_start
        max_row = max_row or None
        if max_row is None:
            # 尺寸未知时顺序读到 EOF，避免每 200 行重新扫描一次工作表 XML。
            stream = ws.iter_rows(min_row=data_start, max_col=max_col, values_only=True)
            try:
                for row_vals in stream:
                    batch.append([self._normalize_cell(value) for value in row_vals])
                    cursor += 1
                    if len(batch) >= 500:
                        yield batch
                        batch = []
            except (ValueError, TypeError):
                # 从首个失败位置进入下方的坏行隔离路径，保留已读行。
                pass
            else:
                if batch:
                    yield batch
                return
            finally:
                stream.close()
        chunk_size = 200
        skipped_rows = 0
        while max_row is None or cursor <= max_row:
            chunk_end = cursor + chunk_size - 1 if max_row is None else min(cursor + chunk_size - 1, max_row)
            try:
                rows = list(
                    ws.iter_rows(min_row=cursor, max_row=chunk_end, max_col=max_col, values_only=True)
                )
            except (ValueError, TypeError) as exc:
                logger.warning(
                    "excel 分块读取失败，改为逐行兜底 table=%s rows=%s-%s: %s",
                    table_name,
                    cursor,
                    chunk_end,
                    exc,
                    exc_info=True,
                )
                rows = []
                for single_row in range(cursor, chunk_end + 1):
                    try:
                        rows.append(
                            next(
                                ws.iter_rows(
                                    min_row=single_row,
                                    max_row=single_row,
                                    max_col=max_col,
                                    values_only=True,
                                )
                            )
                        )
                    except (ValueError, TypeError) as row_exc:
                        # 只跳过这一行：用空值占位，保持行序与行号对齐
                        skipped_rows += 1
                        logger.warning(
                            "excel 单元格类型异常，已跳过该行 table=%s row=%s: %s",
                            table_name,
                            single_row,
                            row_exc,
                        )
                        rows.append(tuple([None] * max_col))
                    except StopIteration:
                        break
            if not rows:
                break
            for row_vals in rows:
                batch.append([self._normalize_cell(value) for value in row_vals])
                if len(batch) >= 500:
                    yield batch
                    batch = []
            if max_row is None and len(rows) < chunk_size:
                break
            cursor = chunk_end + 1
        if skipped_rows:
            logger.warning(
                "excel 导入跳过了 %s 行（单元格类型异常）table=%s", skipped_rows, table_name
            )
        if batch:
            yield batch

    async def execute_query(self, query: str, params=None, limit: int = 1000):
        return await self.preview_data("", limit=limit)

    async def read_raw_bytes(self) -> bytes:
        if not self._file_path:
            return b""
        with open(self._file_path, "rb") as f:
            return f.read(min(8192, os.path.getsize(self._file_path)))

    async def close(self):
        self._dfs.clear()
        self._raw_sheet_info.clear()
        if self._openpyxl_wb:
            self._openpyxl_wb.close()
            self._openpyxl_wb = None
