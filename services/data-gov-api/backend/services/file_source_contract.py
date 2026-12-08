"""Deterministic physical-source references for uploaded tabular files."""

from __future__ import annotations

from typing import Any, Dict


EXCEL_SOURCE_CONTRACT_VERSION = 1
EXCEL_SOURCE_KIND = "excel_column"


def is_legacy_excel_file(file_path: Any) -> bool:
    if not file_path:
        return False
    path_text = str(file_path)
    if path_text.lower().endswith(".xls") and not path_text.lower().endswith(".xlsx"):
        return True
    try:
        with open(path_text, "rb") as handle:
            return handle.read(8).startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    except Exception:
        return False


def excel_physical_key(sheet_name: str, header_row: int, column_index: int) -> str:
    return f"excel:{sheet_name}!R{int(header_row)}C{int(column_index)}"


def build_excel_source_ref(
    *,
    sheet_name: str,
    header_row: int,
    data_start_row: int,
    column_index: int,
    original_name: Any,
    physical_column_count: int,
) -> Dict[str, Any]:
    normalized_original_name = str(original_name).strip() if original_name is not None else ""
    return {
        "source_kind": EXCEL_SOURCE_KIND,
        "contract_version": EXCEL_SOURCE_CONTRACT_VERSION,
        "physical_key": excel_physical_key(sheet_name, header_row, column_index),
        "sheet_name": sheet_name,
        "header_row": int(header_row),
        "data_start_row": int(data_start_row),
        "column_index": int(column_index),
        "original_name": normalized_original_name or None,
        "physical_column_count": int(physical_column_count),
    }
