"""结构化文件解析注册表：按扩展名/内容分派到确定性解析器。

不调用 LLM。支持：
- SLCL/XML（330kV 物理模型等）：层级 + 缩进解析；
- JSON：叶子路径展开为事实；
- CSV/XLSX：每行一条事实；
- PDF/Word/普通叙述文本：明确返回 unsupported（应走文本分块/RAG）。

返回统一的 `StructuredFact` 列表，便于持久化与工具查询。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import csv
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable

from services.structured_xml_facts import StructuredXmlFacts, parse_slcl


@dataclass
class StructuredFact:
    fact_type: str
    fact_key: str
    parent_key: str = ""
    name: str = ""
    path: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class ParsedStructuredDocument:
    parser: str
    items: list[StructuredFact]
    summary: dict[str, Any]
    source_path: str


SUPPORTED_EXTENSIONS = {".xml", ".slcl", ".txt", ".json", ".csv", ".xlsx", ".xlsm"}
UNSUPPORTED_TEXT_EXTENSIONS = {".pdf", ".doc", ".docx", ".md", ".html", ".htm"}


def _safe_key(value: str, *, limit: int = 500) -> str:
    text = str(value or "").strip() or "unknown"
    return text[:limit]


def _connection_key(item: dict[str, Any]) -> str:
    raw = json.dumps(item, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]
    return f"connection:{digest}"


def _slcl_items(facts: StructuredXmlFacts) -> list[StructuredFact]:
    type_names = {
        "regions": "region",
        "cubicles": "cubicle",
        "units": "unit",
        "boards": "board",
        "terminals": "terminal",
        "terminal_blocks": "terminal_block",
        "cterminals": "cterminal",
    }
    items: list[StructuredFact] = []
    seen: dict[tuple[str, str], int] = {}
    parent_fields = {
        "region": "substation_name",
        "cubicle": "region_name",
        "unit": "cubicle_name",
        "board": "unit_name",
        "terminal": "board_name",
        "terminal_block": "cubicle_name",
        "cterminal": "terminal_block_name",
    }
    for attr_name, fact_type in type_names.items():
        for item in getattr(facts, attr_name):
            path = str(item.get("path") or item.get("name") or "")
            parent_key = str(item.get(parent_fields.get(fact_type, "")) or "")
            base_key = _safe_key(path or item.get("name") or "")
            seen[(fact_type, base_key)] = seen.get((fact_type, base_key), 0) + 1
            fact_key = base_key if seen[(fact_type, base_key)] == 1 else f"{base_key}#{seen[(fact_type, base_key)]}"
            items.append(StructuredFact(
                fact_type=fact_type,
                fact_key=fact_key,
                parent_key=_safe_key(parent_key),
                name=str(item.get("name") or ""),
                path=str(path),
                payload=item,
            ))
    for item in facts.connections:
        base_key = _connection_key(item)
        seen[( "connection", base_key)] = seen.get(("connection", base_key), 0) + 1
        count = seen[("connection", base_key)]
        items.append(StructuredFact(
            fact_type="connection",
            fact_key=base_key if count == 1 else f"{base_key}#{count}",
            parent_key=_safe_key(item.get("source") or ""),
            name=str(item.get("target") or ""),
            path=f"{item.get('source')} -> {item.get('target')}",
            payload=item,
        ))
    return items


def _json_items(value: Any, *, path: str = "$") -> Iterable[StructuredFact]:
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            yield from _json_items(child, path=child_path)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _json_items(child, path=f"{path}[{index}]")
    else:
        yield StructuredFact(
            fact_type="json_value",
            fact_key=_safe_key(path),
            name=_safe_key(path.rsplit(".", 1)[-1].split("[", 1)[0]),
            path=path,
            payload={"value": value},
        )


def _json_document_items(path: Path) -> list[StructuredFact]:
    value = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    return list(_json_items(value))


def _row_items(rows: Iterable[dict[str, Any]], *, parser: str) -> list[StructuredFact]:
    items: list[StructuredFact] = []
    for index, row in enumerate(rows):
        normalized = {str(key): value for key, value in row.items()}
        name = ""
        for candidate in ("name", "名称", "id", "ID", "code", "编码"):
            if normalized.get(candidate) not in (None, ""):
                name = str(normalized[candidate])
                break
        items.append(StructuredFact(
            fact_type="row",
            fact_key=_safe_key(f"{parser}:{index}"),
            name=_safe_key(name),
            path=_safe_key(f"row[{index}]"),
            payload=normalized,
        ))
    return items


def _csv_items(path: Path) -> list[StructuredFact]:
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        return _row_items(csv.DictReader(handle), parser="csv")


def _xlsx_items(path: Path) -> list[StructuredFact]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    items: list[StructuredFact] = []
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            header = next(rows, None)
            if not header:
                continue
            headers = [str(value or f"col_{index}") for index, value in enumerate(header)]
            sheet_rows = (
                {headers[index]: value for index, value in enumerate(row) if index < len(headers)}
                for row in rows
            )
            items.extend(_row_items(sheet_rows, parser=f"xlsx:{sheet.title}"))
    finally:
        workbook.close()
    return items


def parse_structured_document(path: str | Path, *, file_name: str = "") -> ParsedStructuredDocument:
    physical = Path(path)
    name = str(file_name or physical.name)
    suffix = physical.suffix.lower() or Path(name).suffix.lower()
    if not physical.exists():
        raise FileNotFoundError(f"源文件不存在：{physical}")
    if suffix in UNSUPPORTED_TEXT_EXTENSIONS:
        raise ValueError(
            f"{suffix} 属于叙述型文档，不走结构化解析；请使用文本分块/选择性索引（parser registry 未支持 {suffix}）。"
        )
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"不支持的结构化格式：{suffix or '无扩展名'}；支持 {sorted(SUPPORTED_EXTENSIONS)}")

    if suffix in {".xml", ".slcl"} or (suffix == ".txt" and _looks_like_slcl(physical)):
        facts = parse_slcl(physical)
        items = _slcl_items(facts)
        return ParsedStructuredDocument(
            parser="slcl_structured_xml",
            items=items,
            summary={**facts.summary(), "fact_total": len(items)},
            source_path=str(physical),
        )
    if suffix == ".json":
        items = _json_document_items(physical)
        return ParsedStructuredDocument(
            parser="json_flat",
            items=items,
            summary={"fact_total": len(items), "format": "json"},
            source_path=str(physical),
        )
    if suffix == ".csv":
        items = _csv_items(physical)
        return ParsedStructuredDocument(
            parser="csv_rows",
            items=items,
            summary={"fact_total": len(items), "format": "csv"},
            source_path=str(physical),
        )
    items = _xlsx_items(physical)
    return ParsedStructuredDocument(
        parser="xlsx_rows",
        items=items,
        summary={"fact_total": len(items), "format": suffix},
        source_path=str(physical),
    )


def _looks_like_slcl(path: Path) -> bool:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            head = handle.read(4096)
        return "<SLCL" in head or "<Substation" in head
    except Exception:
        return False
