"""AI Runtime attachment processing tools.

These functions are deliberately small, composable Tool units. The API layer
decides when to call them; agents and LangGraph nodes can call the same units.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import re
import tarfile
import uuid
import zipfile
from pathlib import Path
from typing import Any, Iterable
import xml.etree.ElementTree as ET

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from services.json_safety import row_to_json_safe, to_json_safe

logger = logging.getLogger(__name__)


def _safe_table_name(value: str, fallback: str = "table") -> str:
    text = re.sub(r"\s+", "_", str(value or "").strip())
    text = re.sub(r"[^\w\u4e00-\u9fff-]", "_", text)
    return text.strip("_") or fallback


def _normalized_document_asset_name(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    name = Path(text.replace("\\", "/")).name or text
    stem = Path(name).stem or name
    return re.sub(r"\s+", "", stem).casefold()


_DOCUMENT_SOURCE_EXTENSIONS = (".txt", ".md", ".markdown", ".pdf", ".doc", ".docx", ".ppt", ".pptx")
_ARCHIVE_EXTENSIONS = (".zip", ".tar", ".tar.gz", ".tgz")


def _document_source_capabilities() -> dict[str, bool]:
    return {
        "can_extract_knowledge": True,
        "can_model_ontology": True,
        "can_sync_data": False,
        "has_structured_tables": False,
        "has_document_chunks": True,
    }


def _document_parse_metadata(parse_result: dict[str, Any] | None, *, limit_chunks: int | None = None) -> dict[str, Any]:
    parse_result = parse_result or {}
    chunks = parse_result.get("chunks") or []
    if limit_chunks is not None:
        chunks = chunks[:limit_chunks]
    return {
        "parse_kind": parse_result.get("kind"),
        "sections": parse_result.get("sections") or [],
        "chapters": parse_result.get("chapters") or [],
        "chunks": chunks,
        "chapter_count": parse_result.get("chapter_count") or len(parse_result.get("chapters") or []),
        "chunk_count": parse_result.get("chunk_count") or len(parse_result.get("chunks") or []),
        "char_count": parse_result.get("char_count") or len(parse_result.get("text") or ""),
        # 结构画像的**解析事实**：编码、页数、是否走了 OCR、表格块与非空行数。
        # 这些只有解析当时知道，落库后回看不出来，所以必须在写入时记下；
        # 缺字段一律按"未知"处理，不要事后猜（`services/document_structure_profile.py`）。
        **_document_structure_facts(parse_result),
    }


def _document_structure_facts(parse_result: dict[str, Any] | None) -> dict[str, Any]:
    """解析阶段能确定的结构事实（缺失就是缺失，不补默认值）。"""
    parse_result = parse_result or {}
    text = parse_result.get("text")
    if text is None:
        text = "\n\n".join(
            str(chunk.get("content") or "")
            for chunk in (parse_result.get("chunks") or [])
            if isinstance(chunk, dict)
        )
    text = str(text or "")
    facts: dict[str, Any] = {
        "encoding": parse_result.get("encoding"),
        "ocr_used": parse_result.get("ocr_used"),
        "page_count": parse_result.get("page_count"),
        # 非空行数（近似段落数）；空白文本记 0 而不是 None
        "paragraph_count": sum(1 for line in text.splitlines() if line.strip()),
        "char_count": len(text),
        "non_whitespace_char_count": sum(1 for char in text if not char.isspace()),
        "table_count": len(parse_result.get("tables") or []),
    }
    if facts["page_count"] is None:
        page_ends = [
            chunk.get("page_end")
            for chunk in (parse_result.get("chunks") or [])
            if isinstance(chunk, dict) and chunk.get("page_end") is not None
        ]
        if page_ends:
            facts["page_count"] = max(int(value) for value in page_ends)
    return facts


def _json_safe(value: Any) -> Any:
    return to_json_safe(value)


def _infer_data_type(values: Iterable[Any]) -> str:
    seen = [value for value in values if value not in (None, "")]
    if not seen:
        return "text"
    numeric = 0
    integer = 0
    boolean = 0
    date_like = 0
    for value in seen:
        text = str(value).strip()
        if text.lower() in {"true", "false", "是", "否", "0", "1"}:
            boolean += 1
        try:
            number = float(text)
            numeric += 1
            if number.is_integer():
                integer += 1
        except Exception:
            pass
        if re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}", text):
            date_like += 1
    threshold = max(1, int(len(seen) * 0.7))
    if date_like >= threshold:
        return "datetime"
    if integer >= threshold:
        return "integer"
    if numeric >= threshold:
        return "number"
    if boolean >= threshold:
        return "boolean"
    return "text"


def _infer_semantic_type(name: str, values: Iterable[Any] = ()) -> str:
    text = str(name or "").lower()
    if any(token in text for token in ["id", "编号", "编码", "代码", "号"]):
        return "identifier"
    if any(token in text for token in ["amount", "金额", "余额", "价格", "费用"]):
        return "amount"
    if any(token in text for token in ["date", "time", "日期", "时间"]):
        return "time"
    if any(token in text for token in ["status", "状态", "标志", "flag"]):
        return "status"
    if any(token in text for token in ["type", "类型", "类别"]):
        return "category"
    return "text"


def _build_columns(headers: list[str], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    columns = []
    for header in headers:
        values = [row.get(header) for row in rows]
        columns.append({
            "name": header,
            "data_type": _infer_data_type(values),
            "semantic_type": _infer_semantic_type(header, values),
            "nullable": any(value in (None, "") for value in values),
        })
    return columns


def _row_has_values(row: Iterable[Any]) -> bool:
    return any(cell not in (None, "") for cell in row)


def _normalize_header(row: Iterable[Any]) -> list[str]:
    headers = []
    seen: dict[str, int] = {}
    for index, cell in enumerate(row):
        name = str(cell).strip() if cell not in (None, "") else f"column_{index + 1}"
        count = seen.get(name, 0)
        seen[name] = count + 1
        headers.append(name if count == 0 else f"{name}_{count + 1}")
    return headers


def _split_excel_row_blocks(raw_rows: list[list[Any]]) -> list[tuple[int, list[list[Any]]]]:
    blocks: list[tuple[int, list[list[Any]]]] = []
    block_start: int | None = None
    current: list[list[Any]] = []
    for row_index, row in enumerate(raw_rows, start=1):
        if not _row_has_values(row):
            if current:
                blocks.append((block_start or 1, current))
                current = []
                block_start = None
            continue
        if block_start is None:
            block_start = row_index
        current.append(row)
    if current:
        blocks.append((block_start or 1, current))
    return blocks


def _build_excel_tables_from_rows(
    *,
    sheet_name: str,
    sheet_index: int,
    raw_rows: list[list[Any]],
    sample_rows: int,
) -> list[dict[str, Any]]:
    from services.data_access_schema_refresh import detect_excel_header_layout

    blocks = _split_excel_row_blocks(raw_rows)
    tables: list[dict[str, Any]] = []
    for block_index, (block_start_row, block_rows) in enumerate(blocks, start=1):
        if not block_rows:
            continue
        relative_header_row, relative_data_start_row, _ = detect_excel_header_layout(block_rows)
        header_row = block_start_row + relative_header_row - 1
        data_start_row = block_start_row + relative_data_start_row - 1
        header_values = block_rows[relative_header_row - 1]
        headers = _normalize_header(header_values)
        data_rows: list[dict[str, Any]] = []
        for row in block_rows[relative_data_start_row - 1 :]:
            record = {
                headers[index]: _json_safe(row[index] if index < len(row) else None)
                for index in range(len(headers))
            }
            if any(value not in (None, "") for value in record.values()):
                data_rows.append(record)
        table_name = _safe_table_name(
            sheet_name if len(blocks) == 1 else f"{sheet_name}_{block_index}",
            f"sheet_{sheet_index + 1}_{block_index}",
        )
        tables.append({
            "table_name": table_name,
            "sheet_name": sheet_name,
            "sheet_index": sheet_index,
            "block_index": block_index,
            "header_row": header_row,
            "data_start_row": data_start_row,
            "columns": _build_columns(headers, data_rows[:sample_rows]),
            "sample_rows": data_rows[:sample_rows],
            "row_count": len(data_rows),
        })
    return tables


async def parse_excel_workbook(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    """Parse an Excel workbook into sheet/table metadata and row samples.

    Supports multiple sheets and multiple simple blocks per sheet. A new block
    starts after a blank row followed by another header row.
    """
    return await asyncio.to_thread(
        _parse_excel_workbook,
        file_path,
        sample_rows,
    )


def _parse_excel_workbook(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    try:
        return _parse_excel_workbook_with_openpyxl(file_path, sample_rows=sample_rows)
    except ValueError as exc:
        if not _is_openpyxl_filter_metadata_error(exc):
            raise
        return _parse_excel_workbook_with_xlsx_xml_fallback(
            file_path,
            sample_rows=sample_rows,
            parse_warning=str(exc),
        )


def _is_openpyxl_filter_metadata_error(exc: Exception) -> bool:
    return "Value must be either numerical or a string containing a wildcard" in str(exc)


def _parse_excel_workbook_with_openpyxl(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    import openpyxl

    workbook = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
    sheets: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    for sheet_index, worksheet in enumerate(workbook.worksheets):
        raw_rows = [
            [_json_safe(cell) for cell in row]
            for row in worksheet.iter_rows(values_only=True)
        ]
        sheets.append({
            "sheet_name": worksheet.title,
            "sheet_index": sheet_index,
            "max_row": worksheet.max_row,
            "max_column": worksheet.max_column,
        })
        tables.extend(_build_excel_tables_from_rows(
            sheet_name=worksheet.title,
            sheet_index=sheet_index,
            raw_rows=raw_rows,
            sample_rows=sample_rows,
        ))
    return {
        "kind": "excel_workbook",
        "parser": "openpyxl",
        "file_path": file_path,
        "file_name": Path(file_path).name,
        "sheets": sheets,
        "tables": tables,
    }


def _parse_excel_workbook_with_xlsx_xml_fallback(
    file_path: str,
    *,
    sample_rows: int = 20,
    parse_warning: str = "",
) -> dict[str, Any]:
    workbook = _read_xlsx_workbook_xml(file_path)
    sheets: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    for sheet_index, sheet in enumerate(workbook):
        sheet_name = sheet["name"]
        raw_rows = sheet["rows"]
        if raw_rows:
            max_column = max(len(row) for row in raw_rows)
        else:
            max_column = 0
        sheets.append({
            "sheet_name": sheet_name,
            "sheet_index": sheet_index,
            "max_row": len(raw_rows),
            "max_column": max_column,
        })
        tables.extend(_build_excel_tables_from_rows(
            sheet_name=sheet_name,
            sheet_index=sheet_index,
            raw_rows=raw_rows,
            sample_rows=sample_rows,
        ))
    return {
        "kind": "excel_workbook",
        "parser": "xlsx_xml_fallback",
        "parse_warning": parse_warning,
        "file_path": file_path,
        "file_name": Path(file_path).name,
        "sheets": sheets,
        "tables": tables,
    }


def _read_xlsx_workbook_xml(file_path: str) -> list[dict[str, Any]]:
    ns = {
        "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
        "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "pkgrel": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    with zipfile.ZipFile(file_path) as archive:
        shared_strings = _read_xlsx_shared_strings(archive, ns)
        workbook_root = ET.fromstring(archive.read("xl/workbook.xml"))
        rel_root = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        rel_targets = {
            rel.attrib.get("Id"): rel.attrib.get("Target")
            for rel in rel_root.findall("pkgrel:Relationship", ns)
        }
        sheets: list[dict[str, Any]] = []
        for sheet_node in workbook_root.findall("main:sheets/main:sheet", ns):
            name = sheet_node.attrib.get("name") or f"Sheet{len(sheets) + 1}"
            rel_id = sheet_node.attrib.get(f"{{{ns['rel']}}}id")
            target = rel_targets.get(rel_id or "")
            if not target:
                continue
            normalized_target = target.lstrip("/")
            sheet_path = normalized_target if normalized_target.startswith("xl/") else f"xl/{normalized_target}"
            rows = _read_xlsx_sheet_rows(archive, sheet_path, shared_strings, ns)
            sheets.append({"name": name, "rows": rows})
        return sheets


def _read_xlsx_shared_strings(archive: zipfile.ZipFile, ns: dict[str, str]) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    values: list[str] = []
    for item in root.findall("main:si", ns):
        parts = [node.text or "" for node in item.findall(".//main:t", ns)]
        values.append("".join(parts))
    return values


def _read_xlsx_sheet_rows(
    archive: zipfile.ZipFile,
    sheet_path: str,
    shared_strings: list[str],
    ns: dict[str, str],
) -> list[list[Any]]:
    root = ET.fromstring(archive.read(sheet_path))
    rows: list[list[Any]] = []
    for row_node in root.findall(".//main:sheetData/main:row", ns):
        values: list[Any] = []
        for cell_node in row_node.findall("main:c", ns):
            cell_ref = cell_node.attrib.get("r") or ""
            column_index = _xlsx_column_index(cell_ref)
            while len(values) < column_index:
                values.append(None)
            values.append(_xlsx_cell_value(cell_node, shared_strings, ns))
        rows.append(values)
    while rows and not _row_has_values(rows[-1]):
        rows.pop()
    return rows


def _xlsx_column_index(cell_ref: str) -> int:
    letters = re.sub(r"[^A-Za-z]", "", str(cell_ref or "")).upper()
    if not letters:
        return 0
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - ord("A") + 1)
    return max(0, index - 1)


def _xlsx_cell_value(cell_node: ET.Element, shared_strings: list[str], ns: dict[str, str]) -> Any:
    cell_type = cell_node.attrib.get("t")
    if cell_type == "inlineStr":
        parts = [node.text or "" for node in cell_node.findall(".//main:t", ns)]
        return "".join(parts)
    value_node = cell_node.find("main:v", ns)
    if value_node is None or value_node.text is None:
        return None
    value = value_node.text
    if cell_type == "s":
        try:
            return shared_strings[int(value)]
        except (IndexError, ValueError):
            return value
    if cell_type == "b":
        return value == "1"
    try:
        number = float(value)
        return int(number) if number.is_integer() else number
    except ValueError:
        return value


async def parse_csv_table(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    return await asyncio.to_thread(_parse_csv_table, file_path, sample_rows)


def _parse_csv_table(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    # 流式解析：只保留 sample_rows 行样本并统计总行数，不把整个文件读进内存。
    # 超过上限的文件直接拒绝，避免超大 CSV 附件撑爆 AI Worker 内存。
    max_parse_bytes = 256 * 1024 * 1024
    path = Path(file_path)
    if path.stat().st_size > max_parse_bytes:
        raise ValueError("CSV 文件过大，附件解析仅支持 256MB 以内的文件")
    encodings = ["utf-8-sig", "utf-8", "gb18030", "gbk"]
    encoding = "utf-8"
    with path.open("rb") as probe:
        head = probe.read(4096)
    for candidate in encodings:
        try:
            head.decode(candidate)
            encoding = candidate
            break
        except UnicodeDecodeError:
            continue
    head_text = head.decode(encoding, errors="replace")
    try:
        dialect = csv.Sniffer().sniff(head_text[:2048], delimiters=[",", ";", "\t", "|"])
    except csv.Error:
        dialect = csv.get_dialect("excel")
    sampled_rows: list[dict[str, Any]] = []
    headers: list[str] = []
    row_count = 0
    with path.open("r", encoding=encoding, errors="replace", newline="") as handle:
        reader = csv.DictReader(handle, dialect=dialect)
        headers = [str(field) for field in (reader.fieldnames or [])]
        for row in reader:
            if row_count < sample_rows:
                sampled_rows.append({str(key): _json_safe(value) for key, value in row.items()})
            row_count += 1
    return {
        "kind": "csv_table",
        "file_path": file_path,
        "file_name": Path(file_path).name,
        "encoding": encoding,
        "delimiter": dialect.delimiter,
        "table_name": _safe_table_name(Path(file_path).stem),
        "columns": _build_columns(headers, sampled_rows),
        "sample_rows": sampled_rows,
        "row_count": row_count,
        "tables": [{
            "table_name": _safe_table_name(Path(file_path).stem),
            "sheet_name": None,
            "columns": _build_columns(headers, sampled_rows),
            "sample_rows": sampled_rows,
            "row_count": row_count,
        }],
    }


def _flatten_json_keys(obj: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(obj, dict):
        result: dict[str, Any] = {}
        for key, value in obj.items():
            next_prefix = f"{prefix}.{key}" if prefix else str(key)
            result.update(_flatten_json_keys(value, next_prefix))
        return result
    if isinstance(obj, list):
        return {prefix: f"array[{len(obj)}]"}
    return {prefix: obj}


def _find_json_records(payload: Any) -> tuple[str, list[Any]]:
    if isinstance(payload, list):
        return "$", payload
    if isinstance(payload, dict):
        for key, value in payload.items():
            if isinstance(value, list) and (not value or isinstance(value[0], dict)):
                return str(key), value
    return "$", [payload]


def _ordered_json_headers(rows: list[dict[str, Any]]) -> list[str]:
    headers: list[str] = []
    seen: set[str] = set()
    for row in rows:
        for key in row.keys():
            if key in seen:
                continue
            seen.add(key)
            headers.append(key)
    return headers


async def parse_json_data(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    return await asyncio.to_thread(_parse_json_data, file_path, sample_rows)


def _parse_json_data(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    lines = Path(file_path).read_text(encoding="utf-8", errors="replace").splitlines()
    if Path(file_path).suffix.lower() == ".jsonl":
        payload: Any = [json.loads(line) for line in lines if line.strip()]
    else:
        payload = json.loads("\n".join(lines))
    record_path, records = _find_json_records(payload)
    normalized = [_flatten_json_keys(record) for record in records]
    headers = _ordered_json_headers(normalized)
    sample = [{key: _json_safe(row.get(key)) for key in headers} for row in normalized[:sample_rows]]
    return {
        "kind": "json_data",
        "file_path": file_path,
        "file_name": Path(file_path).name,
        "record_path": record_path,
        "table_name": _safe_table_name(Path(file_path).stem),
        "columns": _build_columns(headers, sample),
        "sample_rows": sample,
        "row_count": len(normalized),
        "tables": [{
            "table_name": _safe_table_name(Path(file_path).stem),
            "sheet_name": record_path,
            "columns": _build_columns(headers, sample),
            "sample_rows": sample,
            "row_count": len(normalized),
        }],
    }


async def parse_parquet_table(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    """Parse a Parquet file into tabular evidence when pandas/pyarrow exists."""
    return await asyncio.to_thread(_parse_parquet_table, file_path, sample_rows)


def _parse_parquet_table(file_path: str, sample_rows: int = 20) -> dict[str, Any]:
    try:
        import pandas as pd
    except Exception as exc:
        raise RuntimeError("当前运行环境缺少 pandas，无法解析 Parquet 文件。") from exc

    try:
        dataframe = pd.read_parquet(file_path)
    except Exception as exc:
        raise RuntimeError("当前运行环境缺少可用的 Parquet 引擎，无法解析 Parquet 文件。") from exc

    headers = [str(column) for column in dataframe.columns]
    rows = [
        {str(key): _json_safe(value) for key, value in row.items()}
        for row in dataframe.head(sample_rows).to_dict(orient="records")
    ]
    table_name = _safe_table_name(Path(file_path).stem)
    return {
        "kind": "parquet_table",
        "file_path": file_path,
        "file_name": Path(file_path).name,
        "table_name": table_name,
        "columns": _build_columns(headers, rows),
        "sample_rows": rows,
        "row_count": int(len(dataframe)),
        "tables": [{
            "table_name": table_name,
            "sheet_name": None,
            "columns": _build_columns(headers, rows),
            "sample_rows": rows,
            "row_count": int(len(dataframe)),
        }],
    }


def _archive_suffix(name: str) -> str:
    lower = name.lower()
    for suffix in (".tar.gz", ".tgz", ".zip", ".tar"):
        if lower.endswith(suffix):
            return suffix
    return Path(name).suffix.lower()


def _safe_archive_member_path(root: Path, member_name: str) -> Path:
    normalized = str(member_name or "").replace("\\", "/").strip()
    if not normalized or normalized.startswith("/") or normalized.startswith("../") or "/../" in normalized:
        raise ValueError(f"压缩包包含不安全路径：{member_name}")
    target = (root / normalized).resolve()
    root_resolved = root.resolve()
    if root_resolved != target and root_resolved not in target.parents:
        raise ValueError(f"压缩包包含不安全路径：{member_name}")
    return target


def _file_manifest_item(path: Path, root: Path) -> dict[str, Any]:
    relative = path.relative_to(root).as_posix()
    return {
        "relative_path": relative,
        "file_path": str(path),
        "file_name": path.name,
        "suffix": path.suffix.lower(),
        "size": path.stat().st_size,
        "content_type": _content_type_for_name(path.name),
    }


async def extract_archive_file_pack(
    file_path: str,
    *,
    output_root: str | None = None,
    max_files: int = 500,
    max_total_bytes: int = 200 * 1024 * 1024,
) -> dict[str, Any]:
    """Safely extract an archive and return a file-pack manifest for the Agent."""
    return await asyncio.to_thread(
        _extract_archive_file_pack,
        file_path,
        output_root=output_root,
        max_files=max_files,
        max_total_bytes=max_total_bytes,
    )


def _extract_archive_file_pack(
    file_path: str,
    *,
    output_root: str | None = None,
    max_files: int = 500,
    max_total_bytes: int = 200 * 1024 * 1024,
) -> dict[str, Any]:
    archive_path = Path(file_path)
    suffix = _archive_suffix(archive_path.name)
    if suffix not in _ARCHIVE_EXTENSIONS:
        raise ValueError(f"暂不支持的压缩包类型：{archive_path.name}")
    root = Path(output_root or archive_path.parent / f"{archive_path.stem}_unpacked")
    pack_root = (root / _safe_table_name(archive_path.stem, "file_pack")).resolve()
    pack_root.mkdir(parents=True, exist_ok=True)

    extracted: list[Path] = []
    total_bytes = 0

    if suffix == ".zip":
        with zipfile.ZipFile(archive_path) as archive:
            members = [member for member in archive.infolist() if not member.is_dir()]
            if len(members) > max_files:
                raise ValueError(f"压缩包文件数量超过限制：{len(members)} > {max_files}")
            for member in members:
                total_bytes += int(member.file_size or 0)
                if total_bytes > max_total_bytes:
                    raise ValueError("压缩包解压后体积超过限制。")
                target = _safe_archive_member_path(pack_root, member.filename)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as source, target.open("wb") as destination:
                    destination.write(source.read())
                extracted.append(target)
    else:
        mode = "r:gz" if suffix in {".tar.gz", ".tgz"} else "r:"
        with tarfile.open(archive_path, mode) as archive:
            members = [member for member in archive.getmembers() if member.isfile()]
            if len(members) > max_files:
                raise ValueError(f"压缩包文件数量超过限制：{len(members)} > {max_files}")
            for member in members:
                total_bytes += int(member.size or 0)
                if total_bytes > max_total_bytes:
                    raise ValueError("压缩包解压后体积超过限制。")
                target = _safe_archive_member_path(pack_root, member.name)
                target.parent.mkdir(parents=True, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    continue
                with source, target.open("wb") as destination:
                    destination.write(source.read())
                extracted.append(target)

    files = [_file_manifest_item(path, pack_root) for path in sorted(extracted, key=lambda item: item.as_posix())]
    return {
        "kind": "file_pack",
        "file_path": str(archive_path),
        "file_name": archive_path.name,
        "root_path": str(pack_root),
        "file_count": len(files),
        "total_bytes": total_bytes,
        "files": files,
        "summary": f"已安全解包 {len(files)} 个文件",
    }


async def list_file_pack(root_path: str, *, max_files: int = 500) -> dict[str, Any]:
    return await asyncio.to_thread(_list_file_pack, root_path, max_files=max_files)


def _list_file_pack(root_path: str, *, max_files: int = 500) -> dict[str, Any]:
    root = Path(root_path).resolve()
    if not root.exists() or not root.is_dir():
        raise ValueError(f"文件包目录不存在：{root_path}")
    files = []
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix()):
        if path.is_file():
            files.append(_file_manifest_item(path, root))
        if len(files) >= max_files:
            break
    return {
        "kind": "file_pack_manifest",
        "root_path": str(root),
        "file_count": len(files),
        "files": files,
    }


async def read_file_fragment(
    file_path: str,
    *,
    start_line: int = 1,
    max_lines: int = 200,
    max_chars: int = 16000,
) -> dict[str, Any]:
    return await asyncio.to_thread(
        _read_file_fragment,
        file_path,
        start_line=start_line,
        max_lines=max_lines,
        max_chars=max_chars,
    )


def _read_file_fragment(
    file_path: str,
    *,
    start_line: int = 1,
    max_lines: int = 200,
    max_chars: int = 16000,
) -> dict[str, Any]:
    text, encoding = _decode_text_file(file_path)
    lines = text.splitlines()
    start = max(1, int(start_line or 1))
    limit = max(1, int(max_lines or 200))
    selected = lines[start - 1:start - 1 + limit]
    fragment = "\n".join(selected)
    truncated = False
    if len(fragment) > max_chars:
        fragment = fragment[:max_chars]
        truncated = True
    end_line = start + len(selected) - 1 if selected else start
    return {
        "kind": "file_fragment",
        "file_path": file_path,
        "file_name": Path(file_path).name,
        "encoding": encoding,
        "line_start": start,
        "line_end": end_line,
        "total_lines": len(lines),
        "truncated": truncated,
        "text": fragment,
    }


def _decode_text_file(file_path: str) -> tuple[str, str]:
    raw = Path(file_path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _detect_document_chapters(text: str) -> list[dict[str, Any]]:
    """章节识别委托给候选枚举服务（**单一事实源**）：解析落库的章节与第 1 遍的章节候选
    必须是同一套口径，否则"库里的章节树"和"模型看到的章节候选"会对不上。"""
    from services.document_candidate_enumeration import detect_document_sections

    return [
        {key: value for key, value in section.items() if key != "source"}
        for section in detect_document_sections(text)
    ]


def _absolute_parent_key(document_id: str, parent_key: Any) -> str:
    """把切分阶段的相对父块键（`chapter:<no>` / `document`）补成绝对键。

    切分时还不知道文档 ID，写库时必须补全，否则不同文档的"第 1 章"会撞成同一个父块。
    """
    text = str(parent_key or "").strip() or "document"
    prefix = str(document_id or "").strip() or "document"
    return f"{prefix}:{text}"


def _build_document_chunks(
    text: str,
    chapters: list[dict[str, Any]],
    *,
    chunk_chars: int,
    overlap_chars: int | None = None,
    page_offsets: list[tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    """按章节边界 + 长度阈值切分，并给每块带上可回读的定位（行号 + 页码）。

    四件事（2026-09-19）：

    1. **相邻块重叠**：只在同一章节内、因长度切断时重叠尾部若干字符，避免"一份合同的两条相邻
       义务""一句结论的前半句"被切在两个块里各自抽一半。默认取 `chunk_chars` 的 12%。
    2. **行号锚点**：每块记录起止行，便于回读与人工核对。
    3. **页码锚点**：解析阶段给出每页起始字符偏移时，换算出块的 `page_start/page_end`；
       没有页信息（txt/md/docx）时为 None，**不猜**。
    4. **超长行按句切开**（同日修的真实缺陷）：此前只在行边界切分、从不切行内，于是"整章挤在
       一行"的文件（实测某 722k 字小说的 3 个章节各是一行 6.4k–7.6k 字）**无论 `chunk_chars`
       设多小都会产出 4 倍于目标的分片**，重叠也会因为"整行塞不进重叠预算"而静默变成 0。
       现在超长行按句读（。！？；…）切成 ≤ `chunk_chars` 的片段，再按贪心装箱成块；
       同一行的片段之间**不注入换行**，保证正文逐字不变（依据回读要逐字命中）。

    大小口径：**块自身新增的正文 ≤ `chunk_chars`**；重叠是额外上下文，所以一块的
    `char_count` 最多可到 `chunk_chars + 重叠`（默认 1.12 倍），这是有意为之，不是失控。

    5. **父子块（L1/L2）**：每个块带上 `parent_key` / `parent_title` / `parent_start_line` /
       `parent_end_line`。父块 = 章节（识别不到章节时退化为整篇文档）。写库时由写入方把
       `parent_key` 补成绝对键（`<document_id>:chapter:<no>`），这样"抽取/收敛"可以按章节
       记账，而检索与逐块抽取仍用小块——否则一份 72 万字、上百章的资料会变成上千行的
       覆盖矩阵，没人能收敛。

    6. **块正文是原文的逐字切片**（同日修正）：块正文由「起止字符偏移」直接从原文切出来，
       而不是重新拼接行——此前拼接会**吃掉空行**（markdown 访谈稿每段之间都有空行），于是
       "分片正文是原文子串"这条口径在真实文档上悄悄失效：模型若从原始文件里逐字摘引文
       （中间隔着空行），再拿它与分片正文做逐字校验就必然命中不了。换行风格也统一归一成
       `\n`（模型不会输出 `\r`，CRLF 只会让"逐字"变成陷阱），偏移按归一后的文本计算。
    """
    # 换行风格归一：偏移、切片、逐字校验都以归一后的文本为准
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # 只按 "\n" 切（不用 splitlines）：\f、\x0b 等分隔符必须留在行内，否则行偏移全错
    lines = text.split("\n")
    chapter_by_line = sorted(chapters, key=lambda item: int(item.get("line_no") or 0))
    overlap = (
        max(0, int(overlap_chars))
        if overlap_chars is not None
        else max(0, int(chunk_chars * 0.12))
    )
    line_offsets: list[int] = []
    offset = 0
    for line in lines:
        line_offsets.append(offset)
        offset += len(line) + 1

    def _page_of(char_offset: int) -> int | None:
        if not page_offsets:
            return None
        page = None
        for page_no, page_offset in page_offsets:
            if page_offset <= char_offset:
                page = page_no
            else:
                break
        return page

    def _split_line_pieces(line: str, limit: int) -> list[str]:
        """把超长行按句读切成不超过 limit 的片段；找不到句读时退到空格，最后才硬切。"""
        limit = max(1, int(limit))
        if len(line) <= limit:
            return [line]
        pieces: list[str] = []
        remaining = line
        boundaries = "。！？；…!?;"
        while len(remaining) > limit:
            window = remaining[:limit]
            cut = 0
            # 只在窗口后 40% 里找句读，避免把片段切得过碎
            for index in range(len(window) - 1, max(0, len(window) - max(1, limit * 2 // 5)), -1):
                if window[index] in boundaries:
                    cut = index + 1
                    break
            if cut <= 0:
                space = window.rfind(" ")
                cut = space + 1 if space > 0 else limit
            pieces.append(remaining[:cut])
            remaining = remaining[cut:]
        if remaining:
            pieces.append(remaining)
        return pieces

    def _parent_end_line(chapter_no: Any) -> int:
        """父块（章节）的结束行：下一个章节的起始行前一行；最后一章到文末。"""
        if chapter_no is None:
            return len(lines) or 1
        for position, item in enumerate(chapter_by_line):
            if item.get("chapter_no") == chapter_no:
                if position + 1 < len(chapter_by_line):
                    next_line = int(chapter_by_line[position + 1].get("line_no") or 0)
                    return max(int(item.get("line_no") or 1), next_line - 1)
                return len(lines) or int(item.get("line_no") or 1)
        return len(lines) or 1

    chunks: list[dict[str, Any]] = []
    chunks_parent_count: dict[str, int] = {}
    # 每个 part = (行号, 文本, 起始字符偏移, 结束字符偏移)。块正文不靠拼接、而是按
    # [首 part 起点, 末 part 终点] 从原文切片，因此空行、段间空白、行内空白全部原样保留，
    # 「切分只切不改」是构造性成立，不依赖"拼接时刚好没漏"。
    current_parts: list[tuple[int, str, int, int]] = []
    current_length = 0
    current_chapter: dict[str, Any] | None = chapter_by_line[0] if chapter_by_line else None
    next_chapter_index = 1

    def flush(*, carry_overlap: bool) -> None:
        nonlocal current_parts, current_length
        meaningful = [part for part in current_parts if part[1].strip()]
        if not meaningful:
            current_parts, current_length = [], 0
            return
        start_offset = meaningful[0][2]
        end_offset = meaningful[-1][3]
        # strip 只削边界空白，结果仍是原文的连续子串
        content = text[start_offset:end_offset].strip()
        if not content:
            current_parts, current_length = [], 0
            return
        start_line = meaningful[0][0]
        end_line = meaningful[-1][0]
        chapter_no = current_chapter.get("chapter_no") if current_chapter else None
        parent_key = f"chapter:{chapter_no}" if chapter_no is not None else "document"
        parent_title = current_chapter.get("title") if current_chapter else None
        parent_start = int(current_chapter.get("line_no") or 1) if current_chapter else 1
        parent_end = _parent_end_line(chapter_no)
        chunks.append({
            "chunk_index": len(chunks),
            "chapter_no": chapter_no,
            "chapter_title": parent_title,
            "parent_key": parent_key,
            "parent_title": parent_title,
            "parent_start_line": parent_start,
            "parent_end_line": parent_end,
            "parent_chunk_index": chunks_parent_count.get(parent_key, 0),
            "content": content,
            "summary": content[:160],
            "keywords": [],
            "char_count": len(content),
            "token_count": max(1, len(content) // 2),
            "start_line": start_line,
            "end_line": end_line,
            "page_start": _page_of(start_offset),
            "page_end": _page_of(end_offset),
        })
        chunks_parent_count[parent_key] = chunks_parent_count.get(parent_key, 0) + 1
        carry: list[tuple[int, str, int, int]] = []
        if carry_overlap and overlap > 0:
            budget = 0
            for item in reversed(meaningful):
                part_len = len(item[1]) + 1
                if carry and budget + part_len > overlap:
                    break
                if not carry and part_len > overlap:
                    # 整段塞不进重叠预算：退到按字符取尾部，并尽量从句读之后起
                    tail = item[1][-overlap:]
                    for mark in "。！？；":
                        index = tail.find(mark)
                        if 0 <= index < len(tail) - 1:
                            tail = tail[index + 1:]
                            break
                    if tail.strip():
                        carry = [(item[0], tail, item[3] - len(tail), item[3])]
                        budget = len(tail) + 1
                    break
                carry.insert(0, item)
                budget += part_len
        current_parts = carry
        current_length = sum(len(part[1]) + 1 for part in carry)

    for line_no, line in enumerate(lines, start=1):
        while next_chapter_index < len(chapter_by_line) and line_no >= int(chapter_by_line[next_chapter_index].get("line_no") or 0):
            # 章节边界不重叠：跨章节重叠会把上一章的尾巴算进新章
            flush(carry_overlap=False)
            current_chapter = chapter_by_line[next_chapter_index]
            next_chapter_index += 1
        line_start = line_offsets[line_no - 1]
        piece_cursor = 0
        for piece in _split_line_pieces(line, chunk_chars):
            piece_start = line_start + piece_cursor
            piece_cursor += len(piece)
            piece_end = line_start + piece_cursor
            # 追加这一片的真实增量（含它与上一片之间的换行与空行）
            delta = piece_end - (current_parts[-1][3] if current_parts else piece_start)
            if current_length and current_length + delta > chunk_chars:
                flush(carry_overlap=True)
                delta = piece_end - (current_parts[-1][3] if current_parts else piece_start)
            current_parts.append((line_no, piece, piece_start, piece_end))
            current_length = piece_end - current_parts[0][2]
    flush(carry_overlap=False)
    return chunks


def _parse_json_payload(content: str) -> Any:
    raw = str(content or "").strip()
    if not raw:
        return None
    if "```json" in raw:
        raw = raw.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in raw:
        raw = raw.split("```", 1)[1].split("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except Exception:
        for left, right in (("[", "]"), ("{", "}")):
            start = raw.find(left)
            end = raw.rfind(right)
            if start >= 0 and end > start:
                try:
                    return json.loads(raw[start:end + 1])
                except Exception:
                    continue
    return None


def _merge_chunk_enrichment(chunks: list[dict[str, Any]], enrichment: Any) -> list[dict[str, Any]]:
    if isinstance(enrichment, dict):
        enrichment = enrichment.get("chunks") or enrichment.get("items") or []
    if not isinstance(enrichment, list):
        return chunks
    by_index: dict[int, dict[str, Any]] = {}
    for item in enrichment:
        if not isinstance(item, dict):
            continue
        try:
            index = int(item.get("chunk_index"))
        except Exception:
            continue
        by_index[index] = item
    merged: list[dict[str, Any]] = []
    for chunk in chunks:
        index = int(chunk.get("chunk_index") or 0)
        patch = by_index.get(index) or {}
        next_chunk = dict(chunk)
        for key in ("summary", "keywords", "candidate_entities", "candidate_relations", "candidate_events"):
            value = patch.get(key)
            if value not in (None, "", []):
                next_chunk[key] = value
        if patch:
            next_chunk["enrichment_source"] = patch.get("enrichment_source") or "ai"
        merged.append(next_chunk)
    return merged


async def _enrich_document_chunks_with_ai(
    chunks: list[dict[str, Any]],
    *,
    file_name: str,
    document_text: str,
    project_id: int | None = None,
) -> list[dict[str, Any]]:
    if not chunks:
        return chunks
    from app.database import AsyncSessionLocal
    from services.prompt_resolver import PromptResolver
    from utils.llm.manager import llm_manager, LLMRequest

    compact_chunks = [
        {
            "chunk_index": chunk.get("chunk_index"),
            "chapter_title": chunk.get("chapter_title"),
            "content": str(chunk.get("content") or "")[:1600],
        }
        for chunk in chunks[:20]
    ]
    variables = {
        "file_name": file_name,
        "document_preview": str(document_text or "")[:4000],
        "chunks": compact_chunks,
    }
    async with AsyncSessionLocal() as db:
        resolution = await PromptResolver(db).resolve(
            prompt_key="data_access.document_chunk_enrich",
            module="data_access",
            scene="document_parse_enrich",
            project_id=project_id,
            variables=variables,
            fallback=None,
        )
    result = await llm_manager.chat(LLMRequest(
        prompt=resolution.user_prompt,
        system_prompt=resolution.system_prompt,
        temperature=0.1,
        max_tokens=4000,
        metadata={
            "tool": "parse_document_text",
            "prompt_key": "data_access.document_chunk_enrich",
            "file_name": file_name,
            "project_id": project_id,
        },
    ))
    if not result.success:
        raise RuntimeError(result.error or "document chunk enrichment failed")
    parsed = _parse_json_payload(result.content)
    enriched = _merge_chunk_enrichment(chunks, parsed)
    return enriched


def _extract_pptx_text(file_path: str) -> str:
    """Extract slide text from a .pptx package with stdlib only.

    PPTX is a ZIP of OOXML parts; slide text lives in the ``<a:t>`` runs of
    ``ppt/slides/slideN.xml``. Shapes/tables are not typed separately — every
    text run is emitted in slide order so the extraction pipeline can still
    read the complete narrative content without a third-party dependency.
    """
    import re as _re
    import zipfile

    parts: list[str] = []
    try:
        with zipfile.ZipFile(file_path) as archive:
            slide_names = sorted(
                (
                    name
                    for name in archive.namelist()
                    if _re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
                ),
                key=lambda value: int(_re.search(r"(\d+)", value).group(1)),
            )
            if not slide_names:
                raise ValueError("PPTX 包中没有可读取的幻灯片。")
            for index, name in enumerate(slide_names, start=1):
                try:
                    payload = archive.read(name).decode("utf-8", errors="replace")
                except KeyError:
                    continue
                runs = _re.findall(r"<a:t>(.*?)</a:t>", payload, flags=_re.DOTALL)
                cleaned = [
                    _re.sub(r"<[^>]+>", "", run).strip()
                    for run in runs
                ]
                cleaned = [run for run in cleaned if run]
                if cleaned:
                    parts.append(f"【幻灯片 {index}】\n" + "\n".join(cleaned))
    except zipfile.BadZipFile as exc:
        raise ValueError("文件不是有效的 PPTX（ZIP/OOXML）包。") from exc
    if not parts:
        raise ValueError("PPTX 幻灯片中没有可提取的文本内容。")
    return "\n\n".join(parts)


async def parse_document_text(
    file_path: str,
    file_name: str | None = None,
    *,
    chunk_chars: int = 900,
    enrich: bool = False,
    project_id: int | None = None,
) -> dict[str, Any]:
    name = file_name or Path(file_path).name
    result = await asyncio.to_thread(
        _parse_document_text,
        file_path,
        name,
        chunk_chars=chunk_chars,
        enrich=enrich,
    )
    if enrich:
        try:
            result["chunks"] = await _enrich_document_chunks_with_ai(
                result["chunks"],
                file_name=name,
                document_text=result["text"],
                project_id=project_id,
            )
            result["enrichment"]["status"] = "completed"
        except Exception as exc:
            result["enrichment"] = {
                "enabled": True,
                "status": "failed",
                "error": str(exc),
            }
    return result


def _ocr_pdf_binary() -> str | None:
    import shutil

    for candidate in ("/opt/rapidocr-venv/bin/python", "python3", "python"):
        path = shutil.which(candidate)
        if path:
            return path
    return None


def _ocr_pdf_script() -> str | None:
    from pathlib import Path

    candidate = Path("/opt/rapidocr-venv/pdf_ocr.py")
    return str(candidate) if candidate.is_file() else None


def _extract_pdf_with_ocr(file_path: str, *, timeout: int = 600) -> str:
    """PDF → 逐页渲染图片 → RapidOCR 离线 OCR（本地，无需大模型）。

    返回 OCR 识别出的纯文本；venv/脚本不可用或执行失败时返回 ""，
    由调用方回退 pypdf 文本层。
    """
    import subprocess

    python_bin = _ocr_pdf_binary()
    script = _ocr_pdf_script()
    if not python_bin or not script:
        logger.warning("RapidOCR venv/script 不可用，PDF OCR 回退 pypdf 文本层")
        return ""
    try:
        proc = subprocess.run(
            [python_bin, script, str(file_path)],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            tail = (proc.stderr or "")[-400:]
            logger.warning("PDF OCR 失败（exit=%s）：%s", proc.returncode, tail)
            return ""
        return proc.stdout or ""
    except subprocess.TimeoutExpired:
        logger.warning("PDF OCR 超时（%ss）：%s", timeout, file_path)
        return ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("PDF OCR 异常：%s", exc)
        return ""


def _parse_document_text(
    file_path: str,
    file_name: str,
    *,
    chunk_chars: int = 900,
    enrich: bool = False,
) -> dict[str, Any]:
    name = file_name
    lower = name.lower()
    encoding = None
    ocr_used = False
    page_count = None
    page_offsets: list[tuple[int, int]] = []
    if lower.endswith(".docx"):
        from docx import Document

        document = Document(file_path)
        text = "\n".join(paragraph.text for paragraph in document.paragraphs if paragraph.text)
        tables = [
            [[cell.text for cell in row.cells] for row in table.rows]
            for table in document.tables
        ]
    elif lower.endswith(".pdf"):
        from pypdf import PdfReader

        reader = PdfReader(file_path)
        page_count = len(reader.pages)
        page_texts = [
            (page.extract_text() or "").replace("\r\n", "\n").replace("\r", "\n")
            for page in reader.pages
        ]
        # 逐页记录起始偏移，供分片换算页码（此前页码信息在拼成一整段文本时就丢了）
        cursor = 0
        for page_no, page_text in enumerate(page_texts, start=1):
            page_offsets.append((page_no, cursor))
            cursor += len(page_text) + 1
        text = "\n".join(page_texts)
        tables = []
        # 扫描件/图片型 PDF：文本层为空或极少时走 RapidOCR 离线 OCR
        if len(text.strip()) < 100:
            ocr_text = _extract_pdf_with_ocr(file_path)
            if ocr_text.strip():
                text = ocr_text
                # OCR 兜底后**清空页偏移**：OCR 文本与页边界不再对应，硬算页码就是编造
                page_offsets = []
                ocr_used = True
    elif lower.endswith(".pptx"):
        text = _extract_pptx_text(file_path)
        tables = []
    elif lower.endswith(".ppt"):
        # 旧版二进制 PPT（OLE 复合文档）没有可用的轻量解析库；
        # 直接给可操作提示，避免按文本解码出现乱码。
        raise ValueError("旧版 .ppt（二进制格式）暂不支持解析，请用 PowerPoint 另存为 .pptx 后重试。")
    else:
        text, encoding = _decode_text_file(file_path)
        tables = []
    # 换行风格统一在这里归一，后面的预览、章节识别、分片偏移与"逐字命中"校验才对同一份文本
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    sections = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            sections.append({"title": stripped.lstrip("#").strip(), "level": len(stripped) - len(stripped.lstrip("#"))})
    chapters = _detect_document_chapters(text)
    chunks = _build_document_chunks(
        text,
        chapters or sections,
        chunk_chars=max(200, int(chunk_chars or 900)),
        page_offsets=page_offsets or None,
    )
    text_preview = text[:2000]
    summary = ""
    for chunk in chunks:
        candidate = str(chunk.get("summary") or chunk.get("content") or "").strip()
        if candidate:
            summary = candidate[:300]
            break
    enrichment = {"enabled": bool(enrich), "status": "skipped"}
    return {
        "kind": "document_text",
        "file_type": "document",
        "file_path": file_path,
        "file_name": name,
        "text": text,
        "text_preview": text_preview,
        "summary": summary,
        "encoding": encoding,
        # 结构画像事实：页数（PDF 才有）与是否走了 OCR 兜底（= 扫描件信号）
        "page_count": page_count,
        "ocr_used": ocr_used,
        "sections": sections,
        "chapters": chapters,
        "chapter_count": len(chapters),
        "chunks": chunks,
        "chunk_count": len(chunks),
        "document": {
            "file_name": name,
            "content_type": _content_type_for_name(name),
            "char_count": len(text),
            "chapter_count": len(chapters),
            "chunk_count": len(chunks),
            "summary": summary,
            "text_preview": text_preview,
        },
        "enrichment": enrichment,
        "tables": tables,
        "content_type": _content_type_for_name(name),
        "char_count": len(text),
    }


async def inspect_uploaded_file(file_path: str, file_name: str | None = None) -> dict[str, Any]:
    name = file_name or Path(file_path).name
    lower = name.lower()
    # CAD / BIM / 三维模型文件：走确定性解析器（services/model_parsers），
    # 解析结果与文档同形（kind/text/summary/chunks），调用方无需第二套分支。
    # 放在文档兜底之前，避免模型文件被当成文本按编码解码成乱码。
    from services.model_parsers import is_model_file, parse_model_file

    if is_model_file(name):
        return await parse_model_file(file_path, file_name=name)
    if lower.endswith((".xlsx", ".xls")):
        return await parse_excel_workbook(file_path)
    if lower.endswith((".csv", ".tsv")):
        return await parse_csv_table(file_path)
    if lower.endswith((".json", ".jsonl")):
        return await parse_json_data(file_path)
    if lower.endswith(".parquet"):
        return await parse_parquet_table(file_path)
    if lower.endswith(_ARCHIVE_EXTENSIONS):
        return await extract_archive_file_pack(file_path)
    return await parse_document_text(file_path, name)


def _content_type_for_name(file_name: str) -> str:
    lower = file_name.lower()
    from services.model_parsers import content_type_for_model, is_model_file

    if is_model_file(file_name):
        return content_type_for_model(file_name)
    if lower.endswith(".md"):
        return "text/markdown"
    if lower.endswith(".txt"):
        return "text/plain"
    if lower.endswith(".pdf"):
        return "application/pdf"
    if lower.endswith(".docx"):
        return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if lower.endswith(".doc"):
        return "application/msword"
    if lower.endswith(".pptx"):
        return "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    if lower.endswith(".ppt"):
        return "application/vnd.ms-powerpoint"
    if lower.endswith(".json"):
        return "application/json"
    if lower.endswith(".jsonl"):
        return "application/x-ndjson"
    if lower.endswith(".csv"):
        return "text/csv"
    if lower.endswith(".tsv"):
        return "text/tab-separated-values"
    if lower.endswith(".parquet"):
        return "application/vnd.apache.parquet"
    if lower.endswith(".zip"):
        return "application/zip"
    if lower.endswith((".tar", ".tar.gz", ".tgz")):
        return "application/x-tar"
    return "text/plain"


def _datasource_type_for_name(file_name: str) -> str:
    lower = file_name.lower()
    if lower.endswith((".xlsx", ".xls")):
        return "excel"
    if lower.endswith(".csv"):
        return "csv"
    if lower.endswith(".tsv"):
        # 与工作区登记链路同一口径：tsv 归到 csv（connector_manager 也把 tsv 归一成 csv）。
        return "csv"
    if lower.endswith((".json", ".jsonl")):
        return "json"
    if lower.endswith(".parquet"):
        return "parquet"
    if lower.endswith(".sql"):
        # FILE_SOURCE_TYPES 里有 sql，connector_manager 也注册了 SmartSQLConnector。
        # 漏掉它会让 .sql 落到兜底的 "file"，而 "file" 不在 FILE_SOURCE_TYPES 里：
        # 结果 SQL dump 导入直接报「仅支持文件型数据源」（现场 conv_0b9108dadbb1）。
        return "sql"
    if lower.endswith(_DOCUMENT_SOURCE_EXTENSIONS):
        return "document_source"
    return "file"


async def register_as_data_source(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int,
    file_name: str,
    object_key: str,
    attachment_id: str | None,
    file_id: str | None,
    parse_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from app.models import DataSource

    datasource_type = _datasource_type_for_name(file_name)
    if datasource_type == "document_source":
        raise ValueError(
            "非结构化文档应通过知识提取入口登记为知识素材/文档依据，而不是数据源。"
        )
    structure_material: dict[str, Any] | None = None
    if datasource_type == "excel":
        from services.file_storage import file_storage
        from services.structure_semantic_material import (
            load_excel_semantic_material,
            persist_structure_material,
        )

        raw_path = Path(str(object_key or ""))
        physical_path = raw_path if raw_path.is_absolute() else file_storage.base_path / raw_path
        if physical_path.exists():
            try:
                structure_material = load_excel_semantic_material(str(physical_path))
            except Exception:
                # Registration remains available for an uncertain workbook;
                # the normal schema-analysis path will report parse errors.
                structure_material = None
        if structure_material and structure_material.get("classification") == "semantic_only":
            source = await persist_structure_material(
                db,
                project_id=project_id,
                user_id=user_id,
                file_name=file_name,
                object_key=object_key,
                file_id=file_id,
                material=structure_material,
            )
            return {
                "purpose": "structure_material",
                "status": "stored",
                "source_kind": "structure_material",
                "source_id": source.id,
                "datasource_id": None,
                "datasource_type": None,
                "classification": "semantic_only",
                "excluded_sheet_names": [
                    item.get("sheet_name")
                    for item in structure_material.get("sheets") or []
                    if item.get("include_as_table") is False
                ],
                "message": "该 Excel 已识别为结构语义材料，不会作为业务数据源登记。",
            }
    config = {
        "file_path": object_key,
        "file_name": file_name,
        "attachment_id": attachment_id,
        "file_id": file_id,
        "description": "由 AI 工作台附件转为数据源",
    }
    if datasource_type == "csv":
        config.update({
            "encoding": (parse_result or {}).get("encoding", "utf-8"),
            "delimiter": (parse_result or {}).get("delimiter", ","),
            "has_header": True,
        })
    if datasource_type == "excel":
        config["multi_sheet"] = True
        sheet_names = [sheet.get("sheet_name") for sheet in (parse_result or {}).get("sheets", [])]
        if structure_material and not sheet_names:
            sheet_names = [
                item.get("sheet_name")
                for item in structure_material.get("sheets") or []
                if item.get("sheet_name")
            ]
        config["sheet_names"] = sheet_names
        excluded_sheet_names = [
            item.get("sheet_name")
            for item in (structure_material or {}).get("sheets", [])
            if item.get("include_as_table") is False and item.get("sheet_name")
        ]
        if excluded_sheet_names:
            config["schema_recognition_excluded_source_names"] = excluded_sheet_names
    if datasource_type == "document_source":
        document_metadata = {
            "file_name": file_name,
            "mime_type": (parse_result or {}).get("content_type") or _content_type_for_name(file_name),
            "encoding": (parse_result or {}).get("encoding"),
            "char_count": (parse_result or {}).get("char_count") or len((parse_result or {}).get("text") or ""),
            "chapter_count": (parse_result or {}).get("chapter_count") or len((parse_result or {}).get("chapters") or []),
            "chunk_count": (parse_result or {}).get("chunk_count") or len((parse_result or {}).get("chunks") or []),
            "parse_status": "completed" if parse_result else "uploaded",
            "knowledge_status": "pending",
        }
        config.update({
            "storage_mode": "document",
            "capabilities": _document_source_capabilities(),
            "document_metadata": document_metadata,
            "document_parse_result": {
                "kind": (parse_result or {}).get("kind"),
                "sections": (parse_result or {}).get("sections") or [],
                "chapters": (parse_result or {}).get("chapters") or [],
                "chunks": (parse_result or {}).get("chunks") or [],
                "tables": (parse_result or {}).get("tables") or [],
                "text_preview": ((parse_result or {}).get("text") or "")[:4000],
            },
        })

    from services.ontology_modeling_scope import OntologyModelingScopeService

    scope_service = OntologyModelingScopeService(db)
    await scope_service.get_state(project_id, for_update=True)
    previous_scope = await scope_service.resolve_project(project_id)
    datasource = DataSource(
        project_id=project_id,
        name=f"AI工作台导入-{file_name}",
        type=datasource_type,
        config=config,
        status="ready",
    )
    db.add(datasource)
    await db.flush()
    structure_material_source = None
    if structure_material and structure_material.get("classification") == "mixed":
        from services.structure_semantic_material import persist_structure_material

        structure_material_source = await persist_structure_material(
            db,
            project_id=project_id,
            user_id=user_id,
            file_name=file_name,
            object_key=object_key,
            file_id=file_id,
            material=structure_material,
            datasource_id=datasource.id,
        )
    tables = (parse_result or {}).get("tables") or []
    await db.flush()
    if datasource_type == "document_source" and parse_result:
        from app.models.knowledge_v2 import KnowledgeSource
        from app.models import DocumentChunk

        document_id = f"document-source-{datasource.id}"
        for index, chunk in enumerate((parse_result or {}).get("chunks") or []):
            if not isinstance(chunk, dict):
                continue
            content = str(chunk.get("content") or chunk.get("text") or "").strip()
            if not content:
                continue
            chunk_index = int(chunk.get("chunk_index") if chunk.get("chunk_index") is not None else index)
            db.add(DocumentChunk(
                document_id=document_id,
                project_id=project_id,
                datasource_id=datasource.id,
                file_id=file_id,
                chapter_no=chunk.get("chapter_no"),
                chapter_title=chunk.get("chapter_title"),
                chunk_index=chunk_index,
                chunk_key=str(chunk.get("chunk_id") or chunk.get("chunk_key") or f"{document_id}:chunk:{chunk_index}"),
                content=content,
                summary=str(chunk.get("summary") or content[:160]),
                keywords=chunk.get("keywords") if isinstance(chunk.get("keywords"), list) else [],
                token_count=int(chunk.get("token_count") or max(1, len(content) // 2)),
                char_count=int(chunk.get("char_count") or len(content)),
                embedding_id=chunk.get("embedding_id"),
                source_ref={
                    "attachment_id": attachment_id,
                    "file_id": file_id,
                    "chapter_no": chunk.get("chapter_no"),
                    "chapter_title": chunk.get("chapter_title"),
                    "chunk_index": chunk_index,
                    # 行号与页码锚点：回读原文、人工核对时用得上（没有页信息时为 None，不猜）
                    "start_line": chunk.get("start_line"),
                    "end_line": chunk.get("end_line"),
                    "page_start": chunk.get("page_start"),
                    "page_end": chunk.get("page_end"),
                    # 父子块（L1/L2）：父块=章节，绝对键带上文档 ID，供按章节记账与收敛
                    "parent_key": _absolute_parent_key(document_id, chunk.get("parent_key")),
                    "parent_title": chunk.get("parent_title") or chunk.get("chapter_title"),
                    "parent_start_line": chunk.get("parent_start_line"),
                    "parent_end_line": chunk.get("parent_end_line"),
                    "parent_chunk_index": chunk.get("parent_chunk_index"),
                },
            ))
        db.add(KnowledgeSource(
            project_id=project_id,
            source_kind="document_source",
            source_name=file_name,
            datasource_id=datasource.id,
            source_uri=object_key,
            content=(parse_result or {}).get("text") or "",
            content_type=(parse_result or {}).get("content_type") or _content_type_for_name(file_name),
            metadata_json={
                "attachment_id": attachment_id,
                "file_id": file_id,
                "source": "document_source",
                "parse_kind": (parse_result or {}).get("kind"),
                "sections": (parse_result or {}).get("sections") or [],
                "chapters": (parse_result or {}).get("chapters") or [],
                "chunks": (parse_result or {}).get("chunks") or [],
                "chapter_count": (parse_result or {}).get("chapter_count") or 0,
                "chunk_count": (parse_result or {}).get("chunk_count") or 0,
                # 结构画像的解析事实与工作台文档登记路径同源（都要落库，事后回看不出来）
                **_document_structure_facts(parse_result),
            },
            created_by=user_id,
        ))
    await db.flush()
    await scope_service.record_inventory_change(
        project_id=project_id,
        previous_scope_hash=previous_scope.scope_hash,
        reason="datasource_created",
        user_id=user_id,
        details={"datasource_id": int(datasource.id), "source": "ai_workbench_attachment"},
    )
    return {
        "purpose": "data_source",
        "status": "stored",
        "datasource_id": datasource.id,
        "datasource_type": datasource.type,
        "structure_material_source_id": (
            structure_material_source.id if structure_material_source is not None else None
        ),
        "excluded_sheet_names": list(
            (datasource.config or {}).get("schema_recognition_excluded_source_names") or []
        ),
        "table_count": len(tables),
        "chapter_count": (config.get("document_metadata") or {}).get("chapter_count"),
        "chunk_count": (config.get("document_metadata") or {}).get("chunk_count"),
        "capabilities": config.get("capabilities"),
    }


def _serialize_knowledge_asset_file_context(file_record: Any | None) -> dict[str, Any] | None:
    if file_record is None:
        return None
    return {
        "file_id": file_record.file_id,
        "file_name": file_record.file_name,
        "file_path": file_record.file_path,
        "file_type": file_record.file_type,
        "file_size": file_record.file_size,
    }


async def _resolve_knowledge_asset_file_record(
    db: AsyncSession,
    *,
    project_id: int,
    file_id: str | None,
    object_key: str | None,
) -> Any | None:
    from app.models import File

    normalized_object_key = str(object_key or "").replace("\\", "/").strip("/")
    candidate_file_id = str(file_id or "").strip()
    if not candidate_file_id and normalized_object_key:
        match = re.search(r"(file_[A-Za-z0-9]+)", Path(normalized_object_key).name)
        if match:
            candidate_file_id = match.group(1)

    if candidate_file_id:
        file_record = await db.scalar(
            select(File).where(
                File.project_id == project_id,
                File.file_id == candidate_file_id,
                File.is_active.is_(True),
                File.deleted_at.is_(None),
            ).order_by(File.created_at.desc()).limit(1)
        )
        if file_record is not None:
            return file_record

    if not normalized_object_key:
        return None

    result = await db.execute(
        select(File).where(
            File.project_id == project_id,
            File.is_active.is_(True),
            File.deleted_at.is_(None),
        ).order_by(File.created_at.desc())
    )
    for file_record in result.scalars().all():
        stored_path = str(file_record.file_path or "").replace("\\", "/").strip("/")
        if stored_path == normalized_object_key or stored_path.endswith(f"/{normalized_object_key}"):
            return file_record
    return None


def _merge_knowledge_asset_job_options(
    existing: dict[str, Any] | None,
    *,
    attachment_id: str | None,
    file_id: str | None,
    file_context: dict[str, Any] | None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    merged = {
        **dict(existing or {}),
        **dict(options or {}),
        "attachment_id": attachment_id,
        "file_id": file_id,
    }
    if file_context:
        merged.setdefault("file_name", file_context.get("file_name"))
        merged.setdefault("file_path", file_context.get("file_path"))
        merged.setdefault("file_type", file_context.get("file_type"))
        merged.setdefault("file_size", file_context.get("file_size"))
        files = [item for item in (merged.get("files") or []) if isinstance(item, dict)]
        if not any(str(item.get("file_id") or "") == str(file_context.get("file_id") or "") for item in files):
            files.insert(0, file_context)
        merged["files"] = files
        merged["file_ids"] = [
            item.get("file_id")
            for item in files
            if item.get("file_id")
        ]
    return merged


async def _mark_file_as_knowledge_material(
    db: AsyncSession,
    *,
    file_record: Any | None,
    source_id: int,
    job_id: int | None = None,
) -> None:
    if file_record is None:
        return
    metadata = dict(file_record.extra_data or {})
    metadata.update({
        "knowledge_material": True,
        "knowledge_material_source": "harness_agent",
        "knowledge_source_id": source_id,
    })
    if job_id is not None:
        metadata["knowledge_extraction_job_id"] = job_id
    file_record.extra_data = metadata
    await db.flush()


async def register_as_knowledge_asset(
    db: AsyncSession,
    *,
    project_id: int,
    user_id: int,
    file_name: str,
    object_key: str,
    attachment_id: str | None,
    file_id: str | None,
    parse_result: dict[str, Any],
    options: dict[str, Any] | None = None,
    create_extraction_job: bool = True,
) -> dict[str, Any]:
    from app.models.knowledge_v2 import KnowledgeExtractionJob, KnowledgeSource

    file_record = await _resolve_knowledge_asset_file_record(
        db,
        project_id=int(project_id),
        file_id=file_id,
        object_key=object_key,
    )
    if file_record is not None:
        file_id = file_record.file_id
        file_name = file_name or file_record.file_name
    elif file_id:
        file_id = None
    file_context = _serialize_knowledge_asset_file_context(file_record)
    chunks = [chunk for chunk in (parse_result.get("chunks") or []) if isinstance(chunk, dict)]
    if not chunks:
        chunks = _structured_parse_result_chunks(parse_result)
    content = parse_result.get("text")
    if isinstance(content, str) and content.lstrip().startswith("%PDF-"):
        # 有些入口把文件当纯文本解码，parse_result 里其实是 PDF 原始字节；用物理路径
        # 重新按真实扩展名解析一次，避免“AI 对话框能读、知识提取登记失败”。
        raw_path = str(parse_result.get("file_path") or "").strip()
        candidate = Path(raw_path)
        if raw_path and candidate.is_file():
            try:
                reparsed = await parse_document_text(
                    raw_path,
                    candidate.name if candidate.suffix.lower() in {".pdf", ".docx", ".pptx"} else (file_name or candidate.name),
                )
                if str(reparsed.get("text") or "").strip() and not str(reparsed.get("text") or "").lstrip().startswith("%PDF-"):
                    parse_result = reparsed
                    content = parse_result.get("text")
                    chunks = [chunk for chunk in (parse_result.get("chunks") or []) if isinstance(chunk, dict)]
            except Exception:  # noqa: BLE001 - 保留原始错误，不掩盖
                pass
    if not content:
        content = "\n\n".join(str(chunk.get("content") or "") for chunk in chunks).strip()
    if not content:
        content = json.dumps(parse_result, ensure_ascii=False, default=str)
    content = str(content or "")
    # 2026-11-02：PDF 文本层偶尔会带 NUL 字符（字体/编码异常），AI 对话框只读不登记
    # 所以没问题；知识提取登记会把整段当二进制拒绝。先剔除 NUL，再判断是否真的是
    # 未解析的 PDF 字节流（以 %PDF- 开头）；正常文本不应因个别控制字符被判死。
    content = content.replace("\x00", "")
    if content.lstrip().startswith("%PDF-"):
        raise ValueError("文档解析结果仍是二进制内容，无法登记为知识正文；请按真实文件类型重新解析。")
    metadata = {
        "attachment_id": attachment_id,
        "file_id": file_id,
        "source": "ai_workbench_attachment",
        "tables": parse_result.get("tables", []),
        "file": file_context,
        # 2026-10-28：分片正文已经独立落 `document_chunks`，元数据里再存全量分片是重复
        # 存储（76MB 文档实测 metadata_json 9.1MB / 9.8 万片，且每次读来源都要反序列化）。
        # 只保留前 20 片供旧读取面/人工排查，`chunk_count` 仍是全量。
        **_document_parse_metadata({**parse_result, "chunks": chunks}, limit_chunks=20),
    }
    source = None
    if object_key:
        source = await db.scalar(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == project_id,
                KnowledgeSource.source_kind == "document",
                KnowledgeSource.source_uri == object_key,
            ).order_by(KnowledgeSource.id.asc()).limit(1)
        )
    if source is None and file_id:
        result = await db.execute(
            select(KnowledgeSource).where(
                KnowledgeSource.project_id == project_id,
                KnowledgeSource.source_kind == "document",
            ).order_by(KnowledgeSource.id.asc())
        )
        for candidate in result.scalars().all():
            candidate_file_id = (candidate.metadata_json or {}).get("file_id")
            if str(candidate_file_id or "") == str(file_id):
                source = candidate
                break
    if source is None:
        requested_name_key = _normalized_document_asset_name(file_name) or _normalized_document_asset_name(object_key)
        if requested_name_key:
            result = await db.execute(
                select(KnowledgeSource).where(
                    KnowledgeSource.project_id == project_id,
                    KnowledgeSource.source_kind == "document",
                ).order_by(KnowledgeSource.id.asc())
            )
            for candidate in result.scalars().all():
                metadata_json = candidate.metadata_json or {}
                candidate_keys = {
                    _normalized_document_asset_name(candidate.source_name),
                    _normalized_document_asset_name(candidate.source_uri),
                    _normalized_document_asset_name(metadata_json.get("file_name")),
                    _normalized_document_asset_name(metadata_json.get("original_filename")),
                }
                if requested_name_key in candidate_keys:
                    source = candidate
                    break

    reused_source = source is not None
    if source is None:
        source = KnowledgeSource(
            project_id=project_id,
            source_kind="document",
            source_name=file_name,
            source_uri=object_key,
            content=content,
            content_type=parse_result.get("content_type") or _content_type_for_name(file_name),
            metadata_json=metadata,
            created_by=user_id,
        )
        db.add(source)
        await db.flush()
    else:
        source.source_name = source.source_name or file_name
        source.source_uri = source.source_uri or object_key
        source.content = content
        source.content_type = parse_result.get("content_type") or source.content_type or _content_type_for_name(file_name)
        source.metadata_json = {
            **(source.metadata_json or {}),
            **metadata,
        }
        await db.flush()

    await _replace_knowledge_source_document_chunks(
        db,
        project_id=project_id,
        source_id=int(source.id),
        file_id=file_id,
        attachment_id=attachment_id,
        chunks=chunks,
    )

    job = None
    if create_extraction_job:
        job = await db.scalar(
            select(KnowledgeExtractionJob).where(
                KnowledgeExtractionJob.project_id == project_id,
                KnowledgeExtractionJob.source_id == source.id,
                KnowledgeExtractionJob.status.in_(["pending", "running"]),
            ).order_by(KnowledgeExtractionJob.id.asc()).limit(1)
        )
        if job is None:
            job = KnowledgeExtractionJob(
                project_id=project_id,
                source_id=source.id,
                job_type="document_extraction",
                status="pending",
                progress=0,
                current_step="已登记知识资产，等待知识提取",
                options_json=_merge_knowledge_asset_job_options(
                    None,
                    attachment_id=attachment_id,
                    file_id=file_id,
                    file_context=file_context,
                    options=options,
                ),
                created_by=user_id,
            )
            db.add(job)
            await db.flush()
        else:
            job.options_json = _merge_knowledge_asset_job_options(
                job.options_json or {},
                attachment_id=attachment_id,
                file_id=file_id,
                file_context=file_context,
                options=options,
            )
            await db.flush()
    await _mark_file_as_knowledge_material(
        db,
        file_record=file_record,
        source_id=int(source.id),
        job_id=int(job.id) if job is not None else None,
    )
    return {
        "purpose": "knowledge_asset",
        "status": "processing" if job is not None else "ready",
        "source_id": source.id,
        "job_id": job.id if job is not None else None,
        "reused_source": reused_source,
        "chunk_count": len(chunks),
        "summary": f"已登记知识资产：{file_name}，包含 {len(chunks)} 个文档分块",
        "display": {
            "title": "登记知识资产",
            "summary": f"已登记 {file_name}，包含 {len(chunks)} 个文档分块",
            "highlights": [f"{len(chunks)} 个分块"],
            "metrics": {
                "source_id": source.id,
                "job_id": job.id if job is not None else None,
                "chunk_count": len(chunks),
            },
            "action_links": [],
        },
    }


async def _replace_knowledge_source_document_chunks(
    db: AsyncSession,
    *,
    project_id: int,
    source_id: int,
    file_id: str | None,
    attachment_id: str | None,
    chunks: list[dict[str, Any]],
) -> None:
    from app.models import DocumentChunk

    document_id = f"knowledge-source-{source_id}"
    await db.execute(
        delete(DocumentChunk).where(
            DocumentChunk.project_id == int(project_id),
            DocumentChunk.document_id == document_id,
        )
    )
    for index, chunk in enumerate(chunks):
        content = str(chunk.get("content") or chunk.get("text") or "").strip()
        if not content:
            continue
        chunk_index = int(chunk.get("chunk_index") if chunk.get("chunk_index") is not None else index)
        db.add(DocumentChunk(
            document_id=document_id,
            project_id=int(project_id),
            datasource_id=None,
            file_id=file_id,
            chapter_no=chunk.get("chapter_no"),
            chapter_title=chunk.get("chapter_title"),
            chunk_index=chunk_index,
            chunk_key=f"{document_id}:chunk:{chunk_index}",
            content=content,
            summary=str(chunk.get("summary") or content[:160]),
            keywords=chunk.get("keywords") if isinstance(chunk.get("keywords"), list) else [],
            token_count=int(chunk.get("token_count") or max(1, len(content) // 2)),
            char_count=int(chunk.get("char_count") or len(content)),
            embedding_id=chunk.get("embedding_id"),
            source_ref={
                "knowledge_source_id": int(source_id),
                "attachment_id": attachment_id,
                "file_id": file_id,
                "chapter_no": chunk.get("chapter_no"),
                "chapter_title": chunk.get("chapter_title"),
                "chunk_index": chunk_index,
                # 父子块（L1/L2）：小块是检索/抽取单元，父块（章节）是账本与差集的记账单元。
                # 这条写入路径是「知识提取任务选中文档」走的入口，缺了这四个键覆盖统计就只能
                # 靠 chapter_no 兜底，父块跨度（起止行）也就丢了。
                "parent_key": _absolute_parent_key(document_id, chunk.get("parent_key")),
                "parent_title": chunk.get("parent_title") or chunk.get("chapter_title"),
                "parent_start_line": chunk.get("parent_start_line"),
                "parent_end_line": chunk.get("parent_end_line"),
                "parent_chunk_index": chunk.get("parent_chunk_index"),
                "start_line": chunk.get("start_line"),
                "end_line": chunk.get("end_line"),
                "page_start": chunk.get("page_start"),
                "page_end": chunk.get("page_end"),
            },
        ))
    await db.flush()


def _structured_parse_result_chunks(parse_result: dict[str, Any]) -> list[dict[str, Any]]:
    tables = [item for item in (parse_result.get("tables") or []) if isinstance(item, dict)]
    chunks: list[dict[str, Any]] = []
    for index, table in enumerate(tables[:50]):
        table_name = str(table.get("table_name") or table.get("sheet_name") or f"表格{index + 1}").strip()
        columns = table.get("columns") if isinstance(table.get("columns"), list) else []
        column_names = [
            str(column.get("name") or column.get("field") or "").strip()
            for column in columns
            if isinstance(column, dict) and str(column.get("name") or column.get("field") or "").strip()
        ]
        sample_rows = table.get("sample_rows") if isinstance(table.get("sample_rows"), list) else []
        lines = [
            f"表名：{table_name}",
            f"Sheet：{table.get('sheet_name')}" if table.get("sheet_name") else "",
            f"行数：{table.get('row_count')}" if table.get("row_count") is not None else "",
            "字段：" + "、".join(column_names[:80]) if column_names else "",
        ]
        if sample_rows:
            lines.append("样本：")
            for row in sample_rows[:5]:
                if isinstance(row, dict):
                    lines.append(json.dumps(row, ensure_ascii=False, default=str))
        content = "\n".join(line for line in lines if line).strip()
        if not content:
            continue
        chunks.append({
            "chunk_index": index,
            "summary": table_name,
            "content": content,
            "source_ref": {
                "sheet_name": table.get("sheet_name"),
                "table_name": table_name,
                "row_count": table.get("row_count"),
            },
        })
    return chunks


async def attach_to_conversation_context(
    db: AsyncSession,
    *,
    conversation: Any,
    attachment_id: str,
    file_name: str,
    object_key: str,
    parse_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from app.models.ai_runtime import ConversationContextItem

    item = ConversationContextItem(
        context_item_id=f"ctx_{uuid.uuid4().hex[:12]}",
        conversation_pk_id=conversation.id,
        item_type="attachment",
        source="ai_runtime_upload",
        scope="session",
        visibility="private",
        domain=conversation.module or "global_ai_workbench",
        related_entity_type="conversation_attachment",
        related_entity_id=attachment_id,
        normalized_content={
            "attachment_id": attachment_id,
            "file_name": file_name,
            "object_key": object_key,
            "parse_summary": {
                "kind": (parse_result or {}).get("kind"),
                "tables": (parse_result or {}).get("tables", [])[:10],
                "sections": (parse_result or {}).get("sections", [])[:20],
                "chapters": (parse_result or {}).get("chapters", [])[:20],
                "chunks": (parse_result or {}).get("chunks", [])[:10],
                "chapter_count": (parse_result or {}).get("chapter_count"),
                "chunk_count": (parse_result or {}).get("chunk_count"),
                "char_count": (parse_result or {}).get("char_count"),
            },
        },
        is_pinned=True,
        is_active=True,
        created_by=getattr(conversation, "owner_user_id", None),
    )
    db.add(item)
    await db.flush()
    return {
        "purpose": "conversation_attachment",
        "status": "stored",
        "context_item_id": item.context_item_id,
    }
