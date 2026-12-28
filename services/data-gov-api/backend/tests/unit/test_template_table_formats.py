"""Real table-format regressions: BIFF .xls, real CSV/TSV and real OOXML .xlsx."""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook

from services.data_access_schema_refresh import (
    _file_connector_config,
    _read_excel_header_values,
    detect_excel_header_layout,
    load_sheet_snapshots,
)
from services.managed_workbook_import import read_template_workbook_tables
from services.template_excel import build_template_layout_plan, validate_template_format


def _layout():
    return {"header_row": 1, "display_row": 2, "type_row": 3, "data_start_row": 4}


def _write_delimited(path: Path, delimiter: str) -> None:
    rows = [
        ["order_id", "amount", "note"],
        ["订单编号", "金额", "备注"],
        ["varchar", "decimal", "varchar"],
        ["SO-1", "12.5", "正常"],
        ["SO-2", "3", ""],
    ]
    path.write_text("\n".join(delimiter.join(row) for row in rows) + "\n", encoding="utf-8")


def _write_xlsx(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "orders"
    for row in [
        ["order_id", "amount", "note"],
        ["订单编号", "金额", "备注"],
        ["varchar", "decimal", "varchar"],
        ["SO-1", 12.5, "正常"],
        ["SO-2", 3, None],
    ]:
        sheet.append(row)
    workbook.save(path)


def _assert_real_sheet(path: Path) -> None:
    snapshots = load_sheet_snapshots(str(path))
    assert snapshots and snapshots[0]["sheet_name"] == "orders"
    assert len(snapshots[0]["preview_rows"]) >= 4
    if path.suffix.lower() in {".xls", ".xlsx"}:
        assert _read_excel_header_values(str(path), "orders", 1) == ["order_id", "amount", "note"]

    plan = build_template_layout_plan(str(path), header_layout=_layout())
    assert [item["table_name"] for item in plan["decisions"]] == ["orders"], plan
    assert validate_template_format(str(path), header_layout=_layout())["valid"] is True
    tables = read_template_workbook_tables(path, declaration=_layout(), table_name="orders")
    assert len(tables) == 1
    table = tables[0]
    assert [column["name"] for column in table["columns"]] == ["order_id", "amount", "note"]
    assert table["rows"][0]["order_id"] == "SO-1"
    assert float(table["rows"][0]["amount"]) == 12.5
    assert table["rows"][0]["note"] == "正常"
    assert float(table["rows"][1]["amount"]) == 3.0


def test_real_biff_binary_xls_template_import_preview_and_refresh(tmp_path):
    fixture = Path(__file__).parent / "fixtures" / "real_template.xls"
    raw = fixture.read_bytes()
    assert raw[:8] == bytes.fromhex("d0cf11e0a1b11ae1")
    assert not raw.lstrip().startswith(b"PK")  # real OLE BIFF, not a renamed OOXML zip
    path = tmp_path / "orders.xls"
    path.write_bytes(raw)
    _assert_real_sheet(path)


def test_real_csv_and_tsv_template_import_preview_and_refresh(tmp_path):
    for suffix, delimiter in ((".csv", ","), (".tsv", "\t")):
        path = tmp_path / f"orders{suffix}"
        _write_delimited(path, delimiter)
        _assert_real_sheet(path)


def test_real_xlsx_template_import_preview_and_refresh(tmp_path):
    path = tmp_path / "orders.xlsx"
    _write_xlsx(path)
    assert path.read_bytes()[:4] == b"PK\x03\x04"
    _assert_real_sheet(path)


def test_single_header_with_short_business_ids_keeps_first_data_row():
    rows = [
        ["payment_id", "order_id", "payment_date", "amount_paid", "method", "note"],
        ["PAY-3001", "ORD-2001", "2025-02-01", "100.00", "card", "首笔, 合成拆分支付"],
        ["PAY-3002", "ORD-2001", "2025-02-01", "25.50", "credit", ""],
        ["PAY-3003", "ORD-2002", "2025-02-02", "40.00", "card", ""],
        ["PAY-3004", "ORD-2003", "2025-02-03", "240.75", "transfer", ""],
    ]
    assert detect_excel_header_layout(rows) == (1, 2, None)


def test_tsv_connector_config_explicitly_uses_tab_delimiter():
    class Source:
        type = "csv"
        config = {"file_path": "projects/7/batch/upload.tsv"}

    configured = _file_connector_config(Source(), 7)
    assert configured["delimiter"] == "\t"
