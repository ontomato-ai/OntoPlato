"""Read one prepared table without collecting its business rows in memory."""
from __future__ import annotations

import csv
import math
from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time
from itertools import chain
from pathlib import Path
from typing import Any, Iterator


@dataclass
class PreparedTable:
    columns: list[dict[str, str]]
    rows: Iterator[dict[str, Any]]
    sheet_name: str | None = None


def _column_names(header) -> list[str]:
    names = []
    seen = set()
    for position, value in enumerate(header, 1):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"第 {position} 列缺少文本字段名")
        name = value.strip()
        if name.casefold() in seen:
            raise ValueError(f"表头包含重复字段名 {name!r}")
        seen.add(name.casefold())
        names.append(name)
    if not names:
        raise ValueError("缺少表头")
    return names


def _excel_scalar_type(value):
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        if -(2**31) <= value < 2**31:
            return "int"
        return "bigint" if -(2**63) <= value < 2**63 else "decimal"
    if isinstance(value, float):
        return "double"
    if isinstance(value, datetime):
        return "timestamp"
    if isinstance(value, date):
        return "date"
    return "string"


def _excel_column_type(kinds):
    if not kinds:
        return "string"
    if len(kinds) == 1:
        return next(iter(kinds))
    if kinds <= {"int", "bigint", "double", "decimal"}:
        return next(kind for kind in ("decimal", "double", "bigint") if kind in kinds)
    if kinds <= {"date", "timestamp"}:
        return "timestamp"
    return "string"


def _text_table(lines, *, sheet_name=None):
    header = next(lines, None)
    if header is None:
        raise ValueError("空文件或空工作表，缺少表头")
    names = _column_names(header)
    columns = [{"name": name, "type": "string"} for name in names]
    kinds = [set() for _ in names] if sheet_name is not None else []

    def rows():
        for index, values in enumerate(lines, 2):
            if sheet_name is not None and len(values) < len(names):
                values.extend([None] * (len(names) - len(values)))
            if len(values) != len(names):
                raise ValueError(f"第 {index} 行有 {len(values)} 列，表头有 {len(names)} 列")
            if kinds:
                for observed, value in zip(kinds, values, strict=True):
                    if value is not None:
                        observed.add(_excel_scalar_type(value))
                # 日期、时间等保留原生值；只有不支持的 Excel 时长对象沿用文本表示。
                values = (value if value is None or isinstance(value, (str, int, float, date, time))
                          else str(value) for value in values)
            yield dict(zip(names, values, strict=True))
        # Finalize once at EOF, including evidence from the last row. CSV/TSV
        # have no native cell types and retain their original text contract.
        for column, observed in zip(columns, kinds):
            column["type"] = _excel_column_type(observed)

    return PreparedTable(columns, rows(), sheet_name)


@contextmanager
def _open_workbook(path):
    from services.connectors.smart_excel import load_streaming_xlsx_workbook

    # An unfinished openpyxl worksheet can keep its ZIP member alive after
    # workbook.close(). Own the underlying file so early receipt reuse releases it too.
    with path.open("rb") as handle:
        with closing(load_streaming_xlsx_workbook(str(path), data_only=False, file_handle=handle)) as workbook:
            yield workbook


def _excel_table(workbook, sheet_name, stack):
    if sheet_name is None:
        if len(workbook.worksheets) != 1:
            raise ValueError("工作簿须指定要导入的工作表 sheet_name")
        sheet_name = workbook.worksheets[0].title
    if sheet_name not in (sheet.title for sheet in workbook.worksheets):
        raise ValueError(f"找不到工作表 {sheet_name!r}")

    sheet = workbook[sheet_name]
    # Producer-supplied dimensions can omit data or pad the header with unused columns.
    sheet.reset_dimensions()
    cells = sheet.iter_rows()
    stack.callback(cells.close)

    def lines():
        for row_number, row in enumerate(cells, 1):
            values = []
            for cell in row:
                if cell.data_type in {"f", "e"}:
                    raise ValueError(f"单元格 {cell.coordinate} 含公式或错误值，请先准备为确定值")
                # Use the platform's Excel semantics: numeric cells are integers or binary
                # floats; exact decimal identifiers should be text or Parquet decimals.
                values.append(cell.value)
            if not values or all(value is None for value in values):
                raise ValueError(f"工作表 {sheet_name!r} 第 {row_number} 行为空")
            yield values

    return _text_table(lines(), sheet_name=sheet_name)


def _arrow_type(dtype):
    import pyarrow as pa
    from services.field_type_contract import canonical_governance_type

    if pa.types.is_decimal(dtype):
        return f"decimal({dtype.precision},{dtype.scale})"
    if pa.types.is_uint64(dtype):
        return "decimal(20,0)"
    if pa.types.is_null(dtype) or pa.types.is_large_string(dtype):
        return canonical_governance_type("string")
    if pa.types.is_dictionary(dtype):
        return _arrow_type(dtype.value_type)
    normalized = canonical_governance_type(str(dtype))
    if normalized and not (pa.types.is_nested(dtype) or pa.types.is_binary(dtype)
                           or pa.types.is_large_binary(dtype) or pa.types.is_fixed_size_binary(dtype)):
        return normalized
    raise ValueError(f"不支持的 Parquet 字段类型 {dtype}，请先整理为标量列")


def _parquet_table(path, stack):
    import pyarrow as pa
    import pyarrow.parquet as pq

    source = stack.enter_context(pq.ParquetFile(path))
    schema = source.schema_arrow
    names = _column_names(schema.names)
    types = [_arrow_type(field.type) for field in schema]
    columns = [dict(name=name, type=dtype) for name, dtype in zip(names, types, strict=True)]

    def rows():
        for batch in source.iter_batches(batch_size=1024, use_threads=False):
            arrays = []
            for array in batch.columns:
                if pa.types.is_dictionary(array.type):
                    array = array.dictionary_decode()
                if pa.types.is_temporal(array.type) or pa.types.is_decimal(array.type):
                    array = array.cast(pa.string())
                arrays.append(array.to_pylist())
            for values in zip(*arrays, strict=True):
                for name, value in zip(names, values, strict=True):
                    if isinstance(value, float) and not math.isfinite(value):
                        raise ValueError(f"Parquet 列 {name!r} 含非有限数值")
                yield dict(zip(names, values, strict=True))

    return PreparedTable(columns, rows())


def _delimited_records(handle, delimiter):
    reader = csv.reader(handle, delimiter=delimiter, strict=True)
    try:
        yield from reader
    except csv.Error as exc:
        raise ValueError(f"分隔文件第 {reader.line_num} 物理行解析失败：{exc}") from exc


@contextmanager
def _open_table(path, sheet_name, workbook):
    suffix = path.suffix.lower()
    with ExitStack() as stack:
        if suffix == ".xlsx":
            table = _excel_table(workbook, sheet_name, stack)
        elif sheet_name is not None:
            raise ValueError("只有 XLSX 支持 sheet_name")
        elif suffix in {".csv", ".tsv"}:
            handle = stack.enter_context(path.open(encoding="utf-8-sig", newline=""))
            table = _text_table(_delimited_records(handle, "," if suffix == ".csv" else "\t"))
        elif suffix == ".parquet":
            table = _parquet_table(path, stack)
        else:
            raise ValueError(f"不支持的表文件格式 {suffix!r}")
        first = next(table.rows, None)
        if first is not None:
            table.rows = chain([first], table.rows)
        yield table


@contextmanager
def open_prepared_table_batch():
    """Yield a sequential table opener. Only the current immutable workbook stays open."""
    with ExitStack() as files:
        current_path = None
        workbook = None

        def open_table(file_path, sheet_name=None):
            nonlocal current_path, workbook
            path = Path(file_path)
            if current_path != path:
                files.close()
                current_path = None
                workbook = None
                if path.suffix.lower() == ".xlsx":
                    workbook = files.enter_context(_open_workbook(path))
                current_path = path
            return _open_table(path, sheet_name, workbook)

        yield open_table


@contextmanager
def open_prepared_table(file_path: Path, sheet_name: str | None = None) -> Iterator[PreparedTable]:
    """Open one Parquet, UTF-8 CSV/TSV or single-header XLSX table for a single pass."""
    with open_prepared_table_batch() as open_table, open_table(file_path, sheet_name) as table:
        yield table
