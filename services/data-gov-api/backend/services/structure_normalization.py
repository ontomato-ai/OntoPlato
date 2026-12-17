"""结构归一化接入：AI 把杂乱工作簿整理成模板格式，导入交给确定性链路。

背景（2026-09-13 实测）：文件接入原来让 Agent 直接产出 ``structure_plan`` /
``layout_plan`` 写库，一次结构写入要 208s；Agent 无法确认自己写对没有，只能反复
``fetch_schemas``（每次 20–26s）再用 ``sleep`` 轮询后台物化，一条会话 4 轮 ~29 分钟
才成一次（见 docs/lessons/decisions.md 同日条目）。

改造后的分工：
- **AI 负责"整理"**：把用户的杂乱工作簿（多级表头、标题行、报告页、中英混合、
  一表多块…）整理成平台已有的模板格式文件；
- **平台负责"导入"**：``template-ingest`` 这条确定性链路做校验 → 写结构 → 提交行物化；
- **平台负责"证明没丢"**：导入前用机器比对源工作簿与归一化工作簿的 Sheet 覆盖与
  非空单元格数，对不上就拒绝导入（不靠模型自觉）。

本模块只提供确定性能力，不含任何模型调用。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from app.log_config import get_logger
from app.time_utils import utc_now_iso

logger = get_logger(__name__)

# 模板格式契约：交给 Agent 的"参考形状"，与 template_excel.TEMPLATE_KINDS 保持一致。
TEMPLATE_LAYOUT_DECLARATION: Dict[str, Any] = {
    "header_row": 1,
    "display_row": 2,
    "type_row": 3,
    "data_start_row": 4,
}
RELATIONSHIP_SHEET_NAME = "_relationships"
#: 行级溯源保留 Sheet（2026-10-14，S1）：模板导入的唯一写入路径下，文档/资料抽取的
#: 「每行锚回原文」不再靠行内 `_source_ref` 列（那会被当业务列写进 schema），
#: 而是随工作簿带一个保留 Sheet，导入时由平台剥离并落到
#: `TableSchema.semantic_metadata.row_evidence`。
ROW_EVIDENCE_SHEET_NAME = "_row_evidence"
ROW_EVIDENCE_COLUMNS = ("sheet_name", "row_index", "file_name", "file_id", "paragraph", "section", "quote")
# 引文校验要能**定位来源文件**才谈得上"逐字命中"：
#   `file_id`（会话附件登记的文件 id）→ `object_key`/`file_path`（存储相对键）→
#   `file_name`（本项目已登记附件同名，或项目存储目录里同名文件）。
# 2026-10-15 真机教训：校验原先**只认前两者**，而平台自己声明的列里最自然的是 `file_name`
# → 按契约填的证据永远记 unknown、`quote_verified_rate` 恒为 0.0（"校验形同虚设还会误导读侧"）。
# 现在 `file_name` 也会被确定性解析（见 `tools/adapters/attachment.py`），**找不到就如实记 unknown，不猜**。
# 报告/说明类 Sheet 的保留名后缀：归一化后这类 Sheet 原样保留，不参与建表
PRESERVED_SHEET_PREFIX = "说明_"

#: 本体绑定保留 Sheet（2026-10-15，用户：「造数是否应该和本体模型匹配？不然又得处理一次」）：
#: AI 造数是**按某个本体修订**生成的，表=对象、列=属性是确定事实；把这份对应随工作簿带出来，
#: 导入后就能**确定性回填**属性来源（`rebind_attribute_source` / `save_ontology_field_mappings`），
#: 而不是让用户再手工映射一遍、或者靠名字猜。列：表名/对象键/对象中文名/列名/属性键/属性中文名/类型/是否身份。
ONTOLOGY_BINDING_SHEET_NAME = "_ontology_binding"
ONTOLOGY_BINDING_COLUMNS = (
    "表名",
    "对象键",
    "对象中文名",
    "列名",
    "属性键",
    "属性中文名",
    "类型",
    "是否身份",
)


def extract_ontology_binding_sheet(file_path: str | Path) -> Dict[str, Dict[str, Any]]:
    """读取 `_ontology_binding` 保留 Sheet：`{表名: {entity_key, entity_name, columns: {列名: {...}}}}`。

    没有这张 Sheet（用户上传的普通 Excel）时返回空字典——绑定是**可选增强**，不改变普通导入行为。
    """
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(filename=str(file_path), read_only=True, data_only=True)
    except Exception:  # noqa: BLE001 - 读不了就当没有绑定（不阻断导入）
        return {}
    try:
        if ONTOLOGY_BINDING_SHEET_NAME not in workbook.sheetnames:
            return {}
        rows = [
            ["" if cell is None else str(cell).strip() for cell in row]
            for row in workbook[ONTOLOGY_BINDING_SHEET_NAME].iter_rows(values_only=True)
        ]
    finally:
        workbook.close()
    if not rows:
        return {}
    header = [cell.lower() for cell in rows[0]]
    index_by_header = {name: index for index, name in enumerate(header) if name}

    def cell(row: list[str], *names: str) -> str:
        for name in names:
            index = index_by_header.get(name.lower())
            if index is not None and index < len(row):
                if row[index]:
                    return row[index]
        return ""

    binding: Dict[str, Dict[str, Any]] = {}
    for row in rows[1:]:
        table_name = cell(row, "表名", "table_name")
        column_name = cell(row, "列名", "column_name")
        if not table_name or not column_name:
            continue
        entry = binding.setdefault(table_name, {
            "entity_key": cell(row, "对象键", "entity_key") or table_name,
            "entity_name": cell(row, "对象中文名", "entity_name"),
            "columns": {},
        })
        entry["columns"][column_name] = {
            "attribute_key": cell(row, "属性键", "attribute_key") or column_name,
            "attribute_name": cell(row, "属性中文名", "attribute_name"),
            "data_type": cell(row, "类型", "data_type"),
            "is_identity": cell(row, "是否身份", "is_identity").lower() in {"是", "true", "1", "y", "yes"},
        }
    return binding


def extract_row_evidence_sheet(file_path: str | Path) -> Dict[str, Dict[int, Dict[str, Any]]]:
    """读取 `_row_evidence` 保留 Sheet，返回 {目标表名: {数据区 0 基行号: 证据}}。

    约定：第 1 行是列名，其余每行一条 `sheet_name | row_index | ...evidence`；
    `row_index` 是**该数据表数据区内的 0 基行号**（与入库后的行顺序一致）。
    没有该 Sheet、文件不是 xlsx、或表头缺列时返回 `{}`（不报错：这是可选约定）。
    """
    path = Path(str(file_path))
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        return {}
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(filename=str(path), read_only=True, data_only=True)
    except Exception:
        return {}
    try:
        if ROW_EVIDENCE_SHEET_NAME not in workbook.sheetnames:
            return {}
        raw_rows = [list(row) for row in workbook[ROW_EVIDENCE_SHEET_NAME].iter_rows(values_only=True)]
    except Exception:
        return {}
    finally:
        try:
            workbook.close()
        except Exception:
            pass
    if not raw_rows:
        return {}
    header = [str(cell or "").strip().lower() for cell in raw_rows[0]]
    if "sheet_name" not in header or "row_index" not in header:
        return {}
    sheet_col = header.index("sheet_name")
    index_col = header.index("row_index")
    evidence: Dict[str, Dict[int, Dict[str, Any]]] = {}
    for row in raw_rows[1:]:
        if not row:
            continue
        raw_table = row[sheet_col] if sheet_col < len(row) else None
        table_name = str(raw_table).strip() if raw_table is not None else ""
        raw_index = row[index_col] if index_col < len(row) else None
        try:
            row_index = int(raw_index)
        except (TypeError, ValueError):
            continue
        if not table_name or row_index < 0:
            continue
        item: Dict[str, Any] = {}
        for position, column in enumerate(header):
            if not column or position in {sheet_col, index_col}:
                continue
            value = row[position] if position < len(row) else None
            if value in (None, ""):
                continue
            item[column] = value
        if item:
            evidence.setdefault(table_name, {})[row_index] = item
    return evidence


def workbook_without_sheets(file_path: str | Path, sheet_names: set[str]) -> str:
    """导出"导入用"副本：删掉保留 Sheet，避免它们被当成业务表建表。

    返回副本路径（`<原名>.ingest<后缀>`，与原文件同目录）；文件不是 xlsx、
    没有要删的 Sheet、或处理失败时**原样返回原路径**（绝不因为这一步让导入失败）。
    """
    path = Path(str(file_path))
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        return str(path)
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(filename=str(path))
    except Exception:
        return str(path)
    try:
        removed = [name for name in list(workbook.sheetnames) if name in sheet_names]
        if not removed:
            return str(path)
        for name in removed:
            del workbook[name]
        target = path.with_name(f"{path.stem}.ingest{path.suffix}")
        workbook.save(str(target))
        return str(target)
    except Exception:
        return str(path)
    finally:
        try:
            workbook.close()
        except Exception:
            pass


def template_contract() -> Dict[str, Any]:
    """模板格式契约（供 Agent 与用户核对，不写死在 system prompt 里）。"""
    from services.template_excel import TEMPLATE_KINDS

    return {
        "workbook": "一个 .xlsx 文件（每个数据 Sheet = 一张表）或一个 .csv/.tsv（一个文件 = 一张表，表名取文件名）",
        "header_rows": {
            "row_1": "英文字段名（建议 snake_case；中文也可以，平台会保留为显示名并另生成技术名）",
            "row_2": "可选：字段中文名",
            "row_3": "可选：字段类型（int/bigint/varchar/text/double/decimal/float/date/datetime/boolean）",
            "row_4": "数据从这一行开始（用声明里的 data_start_row 明确告诉平台）",
        },
        "layout_declaration": dict(TEMPLATE_LAYOUT_DECLARATION),
        "relationships_sheet": {
            "name": RELATIONSHIP_SHEET_NAME,
            "columns": ["原表", "原字段", "目标表", "目标字段", "关系名称"],
            "optional": True,
            "note": "中文/英文表名与字段名都会自动对应；不声明外键就不需要这个 Sheet",
        },
        "preserved_sheets": {
            "rule": "非数据表（说明、报告、字段字典、口径）原样保留，Sheet 名不要改",
            "note": "平台会把这些 Sheet 登记为来源依据，不会被当成数据表；不能直接删除",
        },
        "row_evidence_sheet": {
            "name": ROW_EVIDENCE_SHEET_NAME,
            "columns": list(ROW_EVIDENCE_COLUMNS),
            "optional": True,
            "note": (
                "行级溯源（文档/资料抽取必备）：每行一条『这个数据表第 N 行来自原文哪里』，"
                "row_index 是该表数据区内的 0 基行号；平台导入时剥离这个 Sheet 并把证据落到该表的"
                "行级依据里，不会把 `_source_ref` 之类的列写进业务表"
            ),
        },
        "reference_templates": TEMPLATE_KINDS,
        "rules": [
            "一个源 Sheet 要么整理成一张表（保持 Sheet 名），要么原样保留为说明 Sheet，二者必居其一",
            "不要丢列、不要丢行：需要拆表时在 sheet_mapping 里声明拆分关系",
            "表头行、数据起始行由声明给出，不要依赖平台猜测",
        ],
    }


@dataclass
class SheetFacts:
    """单个 Sheet 的物理事实（一次读取内计算完）。"""

    sheet_name: str
    row_count: Optional[int]
    column_count: int
    non_empty_cells: int
    header_row: Optional[int]
    data_start_row: Optional[int]
    display_row: Optional[int]
    type_row: Optional[int]
    looks_like: str
    reason: str
    first_rows: List[List[str]]

    def as_dict(self) -> Dict[str, Any]:
        return {
            "sheet_name": self.sheet_name,
            "row_count": self.row_count,
            "column_count": self.column_count,
            "non_empty_cells": self.non_empty_cells,
            "header_row": self.header_row,
            "data_start_row": self.data_start_row,
            "display_row": self.display_row,
            "type_row": self.type_row,
            "looks_like": self.looks_like,
            "reason": self.reason,
            "first_rows": self.first_rows,
        }

    def data_region_non_empty(self, preview_rows: List[List[Any]]) -> int:
        from services.data_access_schema_refresh import _first_scalar_text

        start = self.data_start_row or 1
        total = 0
        for row in preview_rows[start - 1:]:
            for cell in row or []:
                if _first_scalar_text(cell).strip():
                    total += 1
        return total


def _cells(row: Any) -> List[str]:
    from services.data_access_schema_refresh import _first_scalar_text

    return [_first_scalar_text(cell) for cell in (row or [])]


def _filled_cells(row: Any) -> List[str]:
    return [value.strip() for value in _cells(row) if value.strip()]


def _row_cell_count(row: Any, *, minimum: int = 2) -> int:
    filled = _filled_cells(row)
    return len(filled) if len(filled) >= minimum else 0


def _header_rows_for_target(declaration: Optional[Dict[str, Any]]) -> set[int]:
    if not declaration:
        return set()
    return {
        int(row) for row in (
            declaration.get("header_row"),
            declaration.get("display_row"),
            declaration.get("type_row"),
        ) if row
    }


def _source_rows_to_skip(
    facts: Dict[str, Any],
    declared_non_data_rows: Optional[List[Any]],
) -> tuple[set[int], bool]:
    """源 Sheet 里「不是数据」的行号；返回 (行号集合, 是否用了推断)。

    优先用 Agent 声明的 ``source_non_data_rows``（它读过文件，最清楚哪几行是标题/表头/
    备注）；没声明时退回平台推断的表头行，并在报告里标注"近似"，让用户知道这次校验弱一些。
    """
    if declared_non_data_rows:
        rows: set[int] = set()
        for value in declared_non_data_rows:
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if number >= 1:
                rows.add(number)
        return rows, False
    skip = {
        row for row in (
            facts.get("header_row"),
            facts.get("display_row"),
            facts.get("type_row"),
        ) if row
    }
    return {int(row) for row in skip}, True


def _data_row_cells(
    facts: Dict[str, Any],
    *,
    skip_rows: Optional[set[int]] = None,
) -> tuple[int, int, List[int]]:
    """统计数据行的非空单元格数、数据行数与这些行的行号（行号用于诊断）。

    ⚠️ 只覆盖 ``facts["_preview_rows"]``（``_SHEET_SNAPSHOT_ROWS``=20 的有界窗口）。
    **不要**用它做"归一化没丢数据"的判定——窗口长度固定，目标多一行表头就少一行数据，
    会稳定假报丢行（真机 conv_1982156b6ebe）。无损判定用 ``_aggregate_sheet_cells``
    （整表流式）。本函数保留给"只看前几行"的轻量诊断用途。
    """
    skip = skip_rows or set()
    cells = 0
    rows = 0
    row_numbers: List[int] = []
    for index, row in enumerate(facts.get("_preview_rows") or [], start=1):
        if index in skip:
            continue
        count = _row_cell_count(row)
        if count:
            cells += count
            rows += 1
            row_numbers.append(index)
    return cells, rows, row_numbers


def _column_lineage(
    *,
    source: Dict[str, Any],
    target_facts: List[Dict[str, Any]],
    source_header_row: Optional[int],
    declaration: Optional[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """目标列 → 源 Sheet（列）的逐列溯源。

    列级溯源要有确定的源表头行才可靠：优先用 Agent 在 ``sheet_mapping.source_header_row``
    里声明的行；没声明就退回平台推断的表头行，并标注 ``source_header_row_inferred``。
    两级表头这类推断不可靠的源文件，匹配不上的列会如实标 ``matched: false``，
    而不是编一个来源出来。
    """
    from services.data_access_schema_refresh import _first_scalar_text

    source_rows = source.get("_preview_rows") or []
    header_row = source_header_row or source.get("header_row")
    inferred = not bool(source_header_row)
    if not header_row or int(header_row) > len(source_rows):
        return []
    source_headers = [
        _first_scalar_text(cell).strip() for cell in (source_rows[int(header_row) - 1] or [])
    ]
    source_by_name = {
        value.casefold(): index + 1 for index, value in enumerate(source_headers) if value
    }
    declaration = declaration or {}
    target_header_row = int(declaration.get("header_row") or 1)
    lineage: List[Dict[str, Any]] = []
    for facts in target_facts:
        rows = facts.get("_preview_rows") or []
        if target_header_row > len(rows):
            continue
        for index, cell in enumerate(rows[target_header_row - 1] or [], start=1):
            target_column = _first_scalar_text(cell).strip()
            if not target_column:
                continue
            source_index = source_by_name.get(target_column.casefold())
            entry = {
                "target_sheet": facts.get("sheet_name"),
                "target_column": target_column,
                "target_column_index": index,
                "source_sheet": source.get("sheet_name"),
                "source_header_row": int(header_row),
                "source_column": source_headers[source_index - 1] if source_index else None,
                "source_column_index": source_index,
                "matched": bool(source_index),
            }
            if inferred:
                entry["source_header_row_inferred"] = True
            lineage.append(entry)
    return lineage


def _suspicious_source_rows(
    facts: Dict[str, Any],
    *,
    skip_rows: Optional[set[int]] = None,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """找出「被算成数据、但看起来像表头/标题」的源行。

    为什么需要：实测（项目 114）Agent 连着三次被无损门禁拦下却看不出差在哪，最后退回
    旧的重路径。把"你可能漏声明的非数据行"直接指出来，模型才能自己收敛。
    """
    from services.data_access_schema_refresh import (
        _is_technical_name,
        _looks_like_header_label,
        _row_ratio,
    )

    skip = skip_rows or set()
    suspicious: List[Dict[str, Any]] = []
    for index, row in enumerate(facts.get("_preview_rows") or [], start=1):
        if index in skip:
            continue
        if not _row_cell_count(row):
            continue
        label_ratio = _row_ratio(row, _looks_like_header_label)
        technical_ratio = _row_ratio(row, _is_technical_name)
        if label_ratio >= 0.6 or technical_ratio >= 0.6:
            suspicious.append({
                "row": index,
                "cells": _row_cell_count(row),
                "values": _filled_cells(row)[:6],
            })
        if len(suspicious) >= limit:
            break
    return suspicious


def inspect_workbook_facts(file_path: str, *, preview_rows: int = 5) -> List[Dict[str, Any]]:
    """一次读取返回全部 Sheet 的物理事实（替代多次 fetch_schemas 回读）。

    支持 `.xlsx`（多 Sheet）与 `.csv` / `.tsv`（单表，表名取文件名）。
    """
    from services.data_access_schema_refresh import (
        _non_empty_values,
        detect_excel_header_layout,
        detect_template_type_row,
        load_sheet_snapshots,
    )
    from services.template_excel import _document_sheet_reason

    snapshots = load_sheet_snapshots(file_path)
    facts: List[Dict[str, Any]] = []
    for snapshot in snapshots:
        rows = snapshot.get("preview_rows") or []
        sheet_name = str(snapshot.get("sheet_name") or "")
        column_count = max((len(row or []) for row in rows), default=0)
        non_empty = sum(1 for row in rows for cell in (row or []) if _cells([cell])[0].strip())
        reason = _document_sheet_reason(snapshot)
        if reason:
            looks_like, header_row, data_start_row, display_row, type_row = (
                "document_or_report", None, None, None, None,
            )
        elif not any(_non_empty_values(row) for row in rows):
            looks_like, reason_body = "empty", "Sheet 内没有任何非空单元格"
            header_row = data_start_row = display_row = type_row = None
            reason = reason_body
        else:
            header_row, data_start_row, display_row = detect_excel_header_layout(rows)
            # 模板是「字段名 / 中文名 / 类型 / 数据」三行表头：通用推断会把类型行当数据行，
            # 这里按内容把类型行认出来并推正数据起始行（否则"推荐声明"会让导入多导一行类型值）。
            type_row, data_start_row = detect_template_type_row(
                rows,
                header_row=header_row,
                data_start_row=data_start_row,
                display_row=display_row,
            )
            looks_like, reason = "data_table", ""
        facts.append(SheetFacts(
            sheet_name=sheet_name,
            row_count=snapshot.get("row_count"),
            column_count=column_count,
            non_empty_cells=non_empty,
            header_row=header_row,
            data_start_row=data_start_row,
            display_row=display_row,
            type_row=type_row,
            looks_like=looks_like,
            reason=reason or "",
            first_rows=[_cells(row)[:8] for row in rows[: max(1, int(preview_rows))]],
        ).as_dict() | {"_preview_rows": rows})
    return facts


def build_inspection(file_path: str, *, preview_rows: int = 5) -> Dict[str, Any]:
    """给 Agent 的工作簿检查结果：Sheet 事实 + 推荐声明 + 模板契约。"""
    from services.template_excel import suggest_template_layout

    facts = inspect_workbook_facts(file_path, preview_rows=preview_rows)
    suggestion = suggest_template_layout(file_path)
    return {
        "file_path": str(file_path),
        "file_name": Path(str(file_path)).name,
        "sheet_count": len(facts),
        "data_table_sheets": [f["sheet_name"] for f in facts if f["looks_like"] == "data_table"],
        "document_or_report_sheets": [
            {"sheet_name": f["sheet_name"], "reason": f["reason"]}
            for f in facts if f["looks_like"] != "data_table"
        ],
        "sheets": [
            {key: value for key, value in f.items() if key != "_preview_rows"} for f in facts
        ],
        "suggested_layout": suggestion.get("suggested"),
        "suggested_layout_label": suggestion.get("suggested_label"),
        "suggestion_reason": suggestion.get("reason"),
        "consistent": suggestion.get("consistent"),
        "template": template_contract(),
    }


def _workbook_sheet_facts(file_path: str) -> List[Dict[str, Any]]:
    return inspect_workbook_facts(file_path)


# 诊断输出里最多列多少个行号（整表口径下数据行可能有几万行，不能全量回灌给模型）
_COUNTED_ROWS_REPORT_LIMIT = 12


def _iter_sheet_rows(file_path: str):
    """按 Sheet 流式产出 ``(sheet_name, row_number_1based, row_values)``。

    与 ``load_sheet_snapshots`` 的 Sheet 名/行号口径一致，但**不受 20 行预览窗口限制**：
    证明"归一化没丢东西"必须在整表上比。真机 conv_1982156b6ebe 里归一化文件按模板契约
    多了一行中文名表头，固定窗口下每个 Sheet 都稳定少一行数据 → 被假报"丢行"。
    恒定内存（逐行产出），不复用 inspect 的 ``_preview_rows``。
    """
    from pathlib import Path

    path = Path(str(file_path))
    suffix = path.suffix.lower()
    if suffix in {".csv", ".tsv", ".tab"}:
        import csv

        from services.text_encoding import detect_text_encoding

        delimiter = "\t" if suffix in {".tsv", ".tab"} else ","
        # 编码按内容探测（GBK/GB18030 现场文件很常见）
        with open(
            path, "r", encoding=detect_text_encoding(path), newline=""
        ) as handle:
            for index, row in enumerate(csv.reader(handle, delimiter=delimiter), start=1):
                yield path.stem, index, list(row)
        return

    from services.data_access_schema_refresh import _is_legacy_excel_file

    if _is_legacy_excel_file(str(path)):
        try:
            import pandas as pd
        except Exception as exc:  # pragma: no cover - 依赖在运行环境里可用
            raise ValueError("缺少 pandas/xlrd，无法读取旧版 Excel 文件") from exc
        excel_file = pd.ExcelFile(str(path))
        try:
            for sheet_name in excel_file.sheet_names:
                frame = pd.read_excel(str(path), sheet_name=sheet_name, header=None)
                for index, row in enumerate(frame.values.tolist(), start=1):
                    yield sheet_name, index, [
                        None if value is None or pd.isna(value) else value for value in row
                    ]
        finally:
            close = getattr(excel_file, "close", None)
            if callable(close):
                close()
        return

    from services.connectors.smart_excel import load_streaming_xlsx_workbook

    workbook = load_streaming_xlsx_workbook(str(path), data_only=True)
    try:
        for sheet_name in workbook.sheetnames:
            worksheet = workbook[sheet_name]
            for index, row in enumerate(worksheet.iter_rows(values_only=True), start=1):
                yield str(sheet_name), index, list(row)
    finally:
        workbook.close()


def _aggregate_sheet_cells(
    file_path: str,
    *,
    skips_by_sheet: Optional[Dict[str, set]] = None,
) -> Dict[str, Dict[str, Any]]:
    """整表口径统计每个 Sheet：数据区非空单元格数 / 数据行数 / 全表非空单元格数。

    数据行判据与 ``_data_row_cells`` 完全一致（≥2 个非空单元格，单格注释行不算），
    只是不再受预览窗口截断。行号列表只保留前 ``_COUNTED_ROWS_REPORT_LIMIT`` 个（诊断用）。
    """
    skips = skips_by_sheet or {}
    aggregates: Dict[str, Dict[str, Any]] = {}
    for sheet_name, row_number, row in _iter_sheet_rows(file_path):
        bucket = aggregates.get(sheet_name)
        if bucket is None:
            bucket = {
                "data_cells": 0,
                "data_rows": 0,
                "row_numbers": [],
                "total_cells": 0,
            }
            aggregates[sheet_name] = bucket
        filled = _filled_cells(row)
        bucket["total_cells"] += len(filled)
        if row_number in (skips.get(sheet_name) or set()):
            continue
        count = len(filled) if len(filled) >= 2 else 0
        if not count:
            continue
        bucket["data_cells"] += count
        bucket["data_rows"] += 1
        if len(bucket["row_numbers"]) < _COUNTED_ROWS_REPORT_LIMIT:
            bucket["row_numbers"].append(row_number)
    return aggregates


def _format_row_numbers(row_numbers: List[int], total_rows: int) -> str:
    if total_rows and len(row_numbers) < total_rows:
        return f"{row_numbers}…（共 {total_rows} 行）"
    return str(row_numbers)


def _target_layout_issues(
    *,
    target_by_name: Dict[str, Dict[str, Any]],
    target_sheets: List[str],
    declaration: Optional[Dict[str, Any]],
    limit: int = 3,
) -> List[str]:
    """目标表「声明与文件对不上」的自检（复用 template_excel 的权威判定）。

    为什么放进无损门禁：声明把真实数据行当表头/中文名行时，导入会**静默丢掉那一行**；
    门禁先拦下时只报"疑似丢行/丢列"，模型没法收敛（真机 conv_1982156b6ebe 就是这么
    在"改文件→被拒→再改"里循环的）。这里把真正的原因直接说出来：哪张表的第几行看着
    是数据行却被声明成了表头/中文名行。
    """
    if not declaration or not declaration.get("header_row"):
        return []
    from services.template_excel import _declared_layout_issues

    messages: List[str] = []
    for name in target_sheets:
        rows = (target_by_name.get(name) or {}).get("_preview_rows") or []
        if not rows:
            continue
        for issue in _declared_layout_issues(
            sheet_name=name, rows=rows, declaration=declaration
        ):
            if str(issue.get("severity") or "") != "error":
                continue
            text = str(issue.get("message") or "").strip()
            if text:
                messages.append(text)
            if len(messages) >= limit:
                return messages
    return messages


def verify_normalization(
    *,
    source_file_path: str,
    target_file_path: str,
    sheet_mapping: Optional[List[Dict[str, Any]]] = None,
    declaration: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """机器校验"归一化没丢东西"。

    ``declaration`` 是本次导入的表头结构声明，用来把目标表的表头行排除在数据统计之外
    （否则「保留了两行表头」会被当成多出数据，掩盖真实丢失）。

    **来源不是工作簿/表格时不适用**（2026-10-15 真机）：文档抽取的来源是散文（.md/.txt/.docx），
    没有单元格可比。以前走到 `inspect_workbook_facts` 会抛 zipfile 的 `File is not a zip file`，
    AI 连试 4 次都被拒、只能放弃 `source_file_path`，于是 P1-B 的引文契约（`_row_evidence`）
    整条空转。现在提前分流：返回 `status="not_applicable"` 并给出可执行指引，
    **放行导入**但绝不声称"通过无损校验"。

    规则（全部为确定性的，不看模型怎么说）：
    1. **覆盖**：源工作簿的每个 Sheet 都必须在 sheet_mapping 里被交代——要么整理成
       一张或多张目标表（target_sheets），要么声明为保留说明 Sheet（`preserve: true`）。
       没有交代的 Sheet 直接判定失败。
    2. **不丢数据**：同一映射组内，目标表的**数据行非空单元格数**之和必须 ≥ 源 Sheet 数据区
       的数据行非空单元格数（只有 ≥2 个非空单元格的行才算数据行，整行一句话的备注行不算——
       这类注释行的信息应并入字段说明或保留 Sheet）。允许因为拆列/拆表而变多，不允许变少。
       **必须在整表口径上比**（`_aggregate_sheet_cells` 流式扫全表）：`inspect_workbook_facts`
       的 20 行预览窗口只能用来看形状——窗口长度固定，目标按模板契约多一行表头就少一行数据，
       会把"没丢"判成"丢了"（真机 conv_1982156b6ebe 就是这个假阳）。
    3. 目标工作簿里出现、但没有任何源 Sheet 映射过来的表也要报出来（可能是 Agent
       凭空造表或漏写映射）。
    """
    source_suffix = Path(str(source_file_path)).suffix.lower()
    if source_suffix not in {"", ".xlsx", ".xlsm", ".xls", ".csv", ".tsv", ".tab"}:
        reason = (
            f"来源 `{Path(str(source_file_path)).name}` 是 {source_suffix}，不是工作簿/表格，"
            "无损单元格校验**不适用**（散文没有单元格可比）。"
            f"文档抽取请把每行引文写进归一化工作簿的保留 Sheet `{ROW_EVIDENCE_SHEET_NAME}`"
            "（列 " + " / ".join(ROW_EVIDENCE_COLUMNS) + "），平台会按逐字引文做确定性校验，"
            "并在导入结果里给出引文校验率。"
        )
        return {
            "passed": False,
            "status": "not_applicable",
            "rule": "lossless_cells",
            "reason": reason,
            "issues": [{"code": "lossless_not_applicable", "message": reason}],
            "source_file_path": str(source_file_path),
        }

    source_facts = inspect_workbook_facts(source_file_path)
    target_facts = inspect_workbook_facts(target_file_path)
    mapping_by_source: Dict[str, Dict[str, Any]] = {}
    for item in sheet_mapping or []:
        if not isinstance(item, dict):
            continue
        source_name = str(item.get("source_sheet") or "").strip()
        if source_name:
            mapping_by_source[source_name] = item

    target_by_name = {
        f["sheet_name"]: f for f in target_facts
        if f["sheet_name"] != RELATIONSHIP_SHEET_NAME
    }
    # 整表口径（恒定内存流式统计）：先按映射算出每个源 Sheet 的非数据行，再对源/目标各扫全表。
    # **不能**用 inspect 的 20 行预览窗口比：窗口长度固定（_SHEET_SNAPSHOT_ROWS=20），
    # 目标按模板契约多一行 display_row（中文名）就少一行数据 → 每个 Sheet 稳定假报"丢行"。
    source_skips: Dict[str, set] = {}
    for source in source_facts:
        source_name = source["sheet_name"]
        item = mapping_by_source.get(source_name)
        if item is None or item.get("preserve"):
            source_skips[source_name] = set()
            continue
        declared_skip, _approximate = _source_rows_to_skip(
            source, item.get("source_non_data_rows")
        )
        source_skips[source_name] = declared_skip
    target_header_rows = _header_rows_for_target(declaration)
    source_aggregates: Dict[str, Dict[str, Any]] = {}
    target_aggregates: Dict[str, Dict[str, Any]] = {}
    try:
        source_aggregates = _aggregate_sheet_cells(
            source_file_path, skips_by_sheet=source_skips
        )
        target_aggregates = _aggregate_sheet_cells(
            target_file_path,
            skips_by_sheet={name: target_header_rows for name in target_by_name},
        )
    except Exception as exc:
        # 扫不动整表时绝不假装"没丢东西"：如实失败，让调用方换一份可读文件再来。
        return {
            "passed": False,
            "issues": [{
                "code": "workbook_unreadable",
                "sheet_name": None,
                "message": f"整表统计失败，无法证明归一化没丢数据：{exc}",
            }],
            "groups": [],
            "source_sheets": [f["sheet_name"] for f in source_facts],
            "target_sheets": [f["sheet_name"] for f in target_facts],
            "rule": "源 Sheet 全覆盖 + 非空单元格数不减少（整表口径）",
        }
    issues: List[Dict[str, Any]] = []
    groups: List[Dict[str, Any]] = []
    claimed_targets: set[str] = set()
    for source in source_facts:
        source_name = source["sheet_name"]
        item = mapping_by_source.get(source_name)
        if item is None:
            issues.append({
                "code": "source_sheet_unaccounted",
                "sheet_name": source_name,
                "message": (
                    f"源 Sheet「{source_name}」没有被交代：请在 sheet_mapping 里说明它整理成了"
                    "哪些目标表（target_sheets），或声明为保留说明 Sheet（preserve=true）。"
                ),
            })
            continue
        if item.get("preserve"):
            if source_name not in target_by_name:
                issues.append({
                    "code": "preserved_sheet_missing",
                    "sheet_name": source_name,
                    "message": (
                        f"源 Sheet「{source_name}」声明为保留，但归一化文件里没有同名 Sheet；"
                        "说明类 Sheet 必须原样保留（Sheet 名不要改）。"
                    ),
                })
                continue
            source_cells = int(
                (source_aggregates.get(source_name) or {}).get("total_cells") or 0
            )
            target_cells = int(
                (target_aggregates.get(source_name) or {}).get("total_cells") or 0
            )
            groups.append({
                "source_sheet": source_name,
                "mode": "preserved",
                "target_sheets": [source_name],
                "source_non_empty": source_cells,
                "target_non_empty": target_cells,
            })
            if target_cells < source_cells:
                issues.append({
                    "code": "cells_lost",
                    "sheet_name": source_name,
                    "message": (
                        f"保留 Sheet「{source_name}」原样有 {source_cells} 个非空单元格，"
                        f"归一化后只有 {target_cells} 个：说明类 Sheet 必须原样保留。"
                    ),
                })
            continue

        target_sheets = [
            str(name).strip() for name in (item.get("target_sheets") or [])
            if str(name).strip()
        ]
        if not target_sheets:
            issues.append({
                "code": "source_sheet_without_target",
                "sheet_name": source_name,
                "message": f"源 Sheet「{source_name}」的映射没有给出 target_sheets。",
            })
            continue
        missing = [name for name in target_sheets if name not in target_by_name]
        if missing:
            issues.append({
                "code": "target_sheet_missing",
                "sheet_name": source_name,
                "message": (
                    f"源 Sheet「{source_name}」声明整理成 {target_sheets}，但归一化文件里"
                    f"找不到：{missing}。"
                ),
            })
            continue
        claimed_targets.update(target_sheets)
        # 源侧排除 Agent 声明的非数据行（没声明就退回平台推断的表头行，并标注"近似"）；
        # 目标侧排除本次声明的表头/中文名/类型行——两侧都不拿表头充数、也不把表头当丢失。
        source_skip, approximate = _source_rows_to_skip(
            source, item.get("source_non_data_rows")
        )
        # 整表口径（与 inspect 的 20 行预览无关）：源侧排除声明的非数据行，目标侧排除本次
        # 声明的表头/中文名/类型行——两侧都不拿表头充数、也不把表头当丢失。
        source_bucket = source_aggregates.get(source_name) or {}
        source_data_cells = int(source_bucket.get("data_cells") or 0)
        source_rows = int(source_bucket.get("data_rows") or 0)
        source_row_numbers = list(source_bucket.get("row_numbers") or [])
        target_cells = 0
        target_rows = 0
        for name in target_sheets:
            target_bucket = target_aggregates.get(name) or {}
            target_cells += int(target_bucket.get("data_cells") or 0)
            target_rows += int(target_bucket.get("data_rows") or 0)
        suspicious = _suspicious_source_rows(source, skip_rows=source_skip)
        group = {
            "source_sheet": source_name,
            "mode": "table",
            "target_sheets": target_sheets,
            "source_data_cells": source_data_cells,
            "source_data_rows": source_rows,
            "source_counted_rows": source_row_numbers,
            "target_cells": target_cells,
            "target_data_rows": target_rows,
        }
        # 逐列溯源：目标列 → 源 Sheet 的哪一列（有确定源表头行时精确匹配，否则标 inferred）
        lineage = _column_lineage(
            source=source,
            target_facts=[target_by_name[name] for name in target_sheets],
            source_header_row=item.get("source_header_row"),
            declaration=declaration,
        )
        if lineage:
            group["column_lineage"] = lineage
        if suspicious:
            group["suspicious_source_rows"] = suspicious
        if approximate:
            group["approximate"] = True
        groups.append(group)
        if target_cells < source_data_cells:
            hint = ""
            if suspicious:
                described = "；".join(
                    f"第 {item['row']} 行（{' / '.join(item['values'])}）"
                    for item in suspicious[:3]
                )
                hint = (
                    f"这些行被计入了数据、但看起来是表头/标题：{described}。"
                    "只把**确实不是数据**的表头/标题/备注行写进 source_non_data_rows；"
                    "不要把真实数据行声明成非数据行——那会让这些行在导入时被丢掉。"
                )
            layout_issues = _target_layout_issues(
                target_by_name=target_by_name,
                target_sheets=target_sheets,
                declaration=declaration,
            )
            if layout_issues:
                hint += (
                    "另外，本次声明与目标表内容对不上（导入会按声明把这些行当表头/中文名行丢掉）："
                    + "；".join(layout_issues)
                )
            issues.append({
                "code": "cells_lost",
                "sheet_name": source_name,
                "message": (
                    f"源 Sheet「{source_name}」数据行有 {source_data_cells} 个非空单元格"
                    f"（{source_rows} 行：{_format_row_numbers(source_row_numbers, source_rows)}），"
                    f"归一化后只对应 {target_cells} 个"
                    f"（{target_rows} 行）：疑似丢行/丢列。{hint}"
                    + (
                        "（本次源侧未声明 source_non_data_rows，行数按平台推断统计）"
                        if approximate else ""
                    )
                ),
                "suspicious_source_rows": suspicious,
            })

    unclaimed = [
        name for name in target_by_name
        if name not in claimed_targets and not any(
            group["source_sheet"] == name for group in groups
        )
    ]
    if unclaimed:
        issues.append({
            "code": "target_sheet_without_source",
            "sheet_name": None,
            "message": (
                f"归一化文件里这些 Sheet 没有任何源 Sheet 映射过来：{unclaimed}。"
                "如果是 Agent 新增的整理结果，请在 sheet_mapping 里把对应源 Sheet 写清楚。"
            ),
        })

    bare_facts = [
        {key: value for key, value in fact.items() if key != "_preview_rows"}
        for fact in source_facts
    ]
    return {
        "passed": not issues,
        "issues": issues,
        "groups": groups,
        "source_sheets": [fact["sheet_name"] for fact in bare_facts],
        "target_sheets": [fact["sheet_name"] for fact in target_facts],
        "rule": "源 Sheet 全覆盖 + 非空单元格数不减少（整表口径）",
    }


# ── 导入编排：登记数据源 → 落声明 → 无损校验 → 确定性模板接入 ────────────────

#: 来源标注的合法取值（只用于审计与文案：AI 生成的源与用户上传的源在数据上完全等价，
#: 唯一差别就是这条标注）。2026-10-15：统一写入路径落地前，staging 路径有
#: `source_provenance`，新路径（模板工作簿导入）漏了 → 真机上两者在库里无法区分。
SOURCE_PROVENANCE_KINDS = frozenset(
    {"ai_generated", "document_extraction", "external_script", "user_upload"}
)


def normalize_source_provenance(raw: Any) -> Optional[Dict[str, Any]]:
    """把调用方给的来源标注规整成落库形状；给不出合法 source_kind 时返回 None。"""
    if not isinstance(raw, Mapping):
        return None
    kind = str(raw.get("source_kind") or "").strip().lower()
    if kind not in SOURCE_PROVENANCE_KINDS:
        return None
    summary = str(raw.get("source_summary") or "").strip()
    normalized: Dict[str, Any] = {
        "source_kind": kind,
        "generated_by": str(raw.get("generated_by") or "harness_agent").strip(),
    }
    if summary:
        normalized["source_summary"] = summary
    return normalized



async def import_normalized_workbook(
    *,
    db,
    project_id: int,
    file_path: str,
    object_key: str,
    file_name: str,
    template_layout: Any,
    datasource_id: Optional[int] = None,
    datasource_name: str = "",
    source_file_path: Optional[str] = None,
    source_object_key: Optional[str] = None,
    sheet_mapping: Optional[List[Dict[str, Any]]] = None,
    source_provenance: Optional[Dict[str, Any]] = None,
    user_id: Optional[int] = None,
    inline_wait_seconds: int = 240,
) -> Dict[str, Any]:
    """把归一化后的工作簿按声明做确定性模板接入。

    顺序刻意如此：**先无损校验、后写库**——校验不过就直接返回失败，绝不落结构。
    作业本身仍走 file-onboarding 流水线（解析→校验→写结构→提交行物化），只是由本工具
    一次调用内联跑完并回读结果，Agent 不需要 sleep 轮询、也不需要回读 schema 核对。
    """
    import asyncio
    import os

    from sqlalchemy import select

    from app.models import DataSource
    from app.models.file_onboarding import FileOnboardingJob
    from services.data_access_schema_refresh import normalize_layout_declaration

    try:
        declaration = normalize_layout_declaration(template_layout)
    except ValueError as exc:
        return {"success": False, "error": str(exc), "error_code": "invalid_template_layout"}
    if not declaration:
        return {
            "success": False,
            "error": (
                "缺少表头结构声明：请给出 {header_row, display_row, type_row, data_start_row}"
                "（用 inspect_workbook 的推荐值核对后传入）。"
            ),
            "error_code": "missing_template_layout",
        }

    verification: Dict[str, Any] = {"skipped": True, "reason": "未提供源工作簿"}
    verification_not_applicable: Optional[Dict[str, Any]] = None
    if source_file_path and os.path.isfile(str(source_file_path)):
        verification = verify_normalization(
            source_file_path=str(source_file_path),
            target_file_path=str(file_path),
            sheet_mapping=sheet_mapping,
            declaration=declaration,
        )
        if verification.get("status") == "not_applicable":
            # 无损单元格校验不适用（来源是散文/文档）：**放行导入**，但如实留痕——
            # 绝不写 `template_normalization_verification`（那会被读成"通过无损校验"），
            # 体检会按 `source_provenance.source_kind` 显示 `not_applicable_document_extraction`。
            # 注意：这里 `result` 还没构造（它在下面），先记局部变量、构造后再合并。
            verification_not_applicable = {
                "status": "not_applicable",
                "reason": verification.get("reason"),
            }
        elif not verification.get("passed"):
            return {
                "success": False,
                "completed": False,
                "error_code": "normalization_not_lossless",
                "error": (
                    "归一化校验未通过，已拒绝导入（没有写任何结构）："
                    + "；".join(issue.get("message", "") for issue in verification["issues"][:5])
                ),
                "verification": verification,
            }
    elif not sheet_mapping:
        return {
            "success": False,
            "error_code": "missing_source_accounting",
            "error": (
                "没有源工作簿路径就无法证明归一化没丢东西：请传 source_file_path（Agent 整理的"
                "原始文件），或在 sheet_mapping 里逐条交代每个源 Sheet 的去向。"
            ),
        }

    # 用户 2026-09-30（真机证据：数据源 457 / job fob_179ac372564948d5a890253d）：
    # 登记时原先**硬编码 type="excel"**，而 Agent 归一化产出的往往是 **.csv**；
    # 于是接入任务按 xlsx(zip) 去校验模板，报「validate_template_format 执行异常：File is not a zip file」，
    # 数据源永远停在 pending、table_count=0 —— 用户看到"数据源建出来了但查不了"。
    # 按**真实扩展名**定类型（与 `tools/adapters/workspace.py` 的 type_map 同一口径）；
    # 注意必须算在 if/else **之外**——重绑（传了 datasource_id）路径同样要用它。
    _ext = Path(str(file_name or "")).suffix.lower()
    _normalized_type = {
        ".csv": "csv", ".tsv": "csv",
        ".xlsx": "excel", ".xls": "excel",
        ".json": "json", ".parquet": "parquet", ".sql": "sql",
    }.get(_ext)
    if not _normalized_type:
        return {
            "success": False,
            "error_code": "unsupported_normalized_file_type",
            "error": f"不支持归一化文件类型：{_ext or '无扩展名'}",
        }

    datasource = None
    if datasource_id:
        datasource = (await db.execute(
            select(DataSource).where(
                DataSource.id == int(datasource_id),
                DataSource.project_id == int(project_id),
            )
        )).scalar_one_or_none()
        if datasource is None:
            return {"success": False, "error": f"数据源不存在或不属于当前项目：{datasource_id}"}
        # 连接器由 DataSource.type 选择。跨格式重绑会让 JSON/Excel 连接器读取 CSV，
        # 必须在名称、绑定或准入状态写入之前拒绝；按表导入可走显式 mode 保留原绑定。
        if str(datasource.type or "").strip().lower() != _normalized_type:
            return {
                "success": False,
                "error_code": "normalized_file_type_mismatch",
                "error": (
                    f"数据源 {datasource_id} 类型 {datasource.type} 与归一化文件类型 {_normalized_type} 不一致；"
                    "请省略 datasource_id 新建匹配格式的数据源，或显式选择 mode 按表导入并保留原文件绑定。"
                ),
            }
    else:
        # 新建意图不通过文件键查找并覆盖已有源；同文件重试更新必须显式指定 ID。
        datasource = DataSource(
            project_id=int(project_id),
            name=datasource_name or f"归一化导入-{file_name}",
            type=_normalized_type,
            status="pending",
            config={},
        )
        db.add(datasource)
        await db.flush()

    # 2026-10-14（S1）：模板导入是 AI 写数据源的唯一写入路径，行级溯源随工作簿带一个
    # `_row_evidence` 保留 Sheet。先取证据，再导出一份**去掉保留 Sheet** 的副本交给接入
    # 流水线——保留 Sheet 既不能被当成业务表，也不该把 `_source_ref` 之类的列写进业务表。
    row_evidence = extract_row_evidence_sheet(file_path)
    ingest_path = (
        workbook_without_sheets(file_path, {ROW_EVIDENCE_SHEET_NAME})
        if row_evidence else str(file_path)
    )

    from services.datasource_row_materialization import _file_row_materialization_lock
    from services.file_import_admission_service import FileImportAdmissionService

    # A rebind starts a new admission lifecycle. Keep it atomic and serialize
    # against workers reading the old file, including their segmented commits.
    async with _file_row_materialization_lock(db, int(datasource.id)):
        if datasource_id or datasource not in db.new:
            await db.refresh(datasource)
        await FileImportAdmissionService(db).prepare_reimport(datasource)
        config = dict(datasource.config or {})
        # 来源 Sheet 清单随新文件更新，不能沿用旧工作簿的覆盖要求。
        try:
            from services.data_access_schema_refresh import load_sheet_snapshots

            config["sheet_names"] = [str(item.get("sheet_name") or "")
                                     for item in load_sheet_snapshots(str(ingest_path))]
        except Exception:
            pass
        config.update({
            # `object_key` 保持原样（数据源身份匹配、下载原始归一化工作簿都靠它）；
            # `file_path` 指向**去掉保留 Sheet 的导入副本**——`_resolved_file_path` 优先读它。
            "file_path": str(ingest_path),
            "object_key": str(object_key),
            "file_name": str(file_name),
            "original_filename": str(file_name),
            "upload_source": "harness.structure_normalization",
            "file_type": _normalized_type,
            # 用户 2026-09-30：template 专属配置**只对真正的表格工作簿（excel）生效**。
            # CSV/JSON 等按普通文件接入走（否则接入任务会拿 zip 校验器去读 CSV，必失败 → 数据源永远 pending）。
            **({
                "parse_mode": "template",
                "ingestion_status": "template_pending",
                "manual_parse": True,
            } if _normalized_type == "excel" else {}),
            "template_layout": declaration,
            "template_layout_source": "harness_normalized",
        })
        # 2026-10-15：来源标注（只用于审计与文案）。真机上 AI 生成的源与用户上传的源在库里
        # 本来完全无法区分——统一写入路径后必须把这一步补上，否则"唯一差别是来源标注"是句空话。
        normalized_provenance = normalize_source_provenance(source_provenance)
        if normalized_provenance:
            config["source_provenance"] = {
                **normalized_provenance,
                "stamped_at": utc_now_iso(),
            }
        if source_object_key:
            config["template_source_object_key"] = str(source_object_key)
            config["template_source_file_name"] = Path(str(source_file_path or "")).name or None
        if verification.get("passed"):
            config["template_normalization_verification"] = {
                "rule": verification.get("rule"),
                "groups": verification.get("groups"),
                "source_sheets": verification.get("source_sheets"),
                "target_sheets": verification.get("target_sheets"),
            }
        datasource.config = config
        datasource.status = "pending"
        if datasource_name:
            datasource.name = datasource_name
        await db.commit()

    from services.file_onboarding import MODE_TEMPLATE, start_onboarding_job

    # 用户 2026-09-30：只有真正的表格工作簿（excel/xlsx）才走「模板模式」（它用 zip 解析器校验工作簿格式）；
    # CSV/JSON/Parquet 等按平台默认的文件接入模式走，否则必然报「File is not a zip file」。
    try:
        started = await start_onboarding_job(
            db,
            project_id=int(project_id),
            datasource_id=int(datasource.id),
            user_id=user_id,
            auto_quality_assess=False,
            **({"mode": MODE_TEMPLATE} if _normalized_type == "excel" else {}),
        )
    except Exception as exc:
        return {
            "success": False,
            "error": f"创建模板接入任务失败：{exc}",
            "datasource_id": int(datasource.id),
            "verification": verification,
        }
    job_id = str(started["job"]["job_id"])

    # 内联跑完：一条调用拿到终态，避免 Agent 用 sleep + job_output 反复轮询
    result: Dict[str, Any] = {
        "success": True,
        "datasource_id": int(datasource.id),
        "job_id": job_id,
        "layout": declaration,
        "verification": verification,
    }
    if verification_not_applicable:
        # 明确告知"无损单元格校验不适用"及该怎么走引文契约（不要被读成"通过了无损校验"）
        result["normalization_verification"] = verification_not_applicable
    wait_seconds = max(0, int(inline_wait_seconds or 0))
    if wait_seconds:
        from services.file_onboarding import run_onboarding_job

        try:
            await asyncio.wait_for(run_onboarding_job(job_id), timeout=wait_seconds)
            result["waited"] = True
        except asyncio.TimeoutError:
            result["waited"] = False
            result["note"] = (
                f"接入任务仍在后台执行（超过 {wait_seconds}s）：请用 job_output 查看 "
                f"{job_id} 的进度，不要重复提交。"
            )
        except Exception as exc:  # 步骤失败在 job 里已落库，这里只回报
            result["waited"] = True
            result["run_error"] = str(exc)

    job = (await db.execute(
        select(FileOnboardingJob).where(FileOnboardingJob.job_id == job_id)
    )).scalar_one_or_none()
    serialized: Dict[str, Any] = {}
    if job is not None:
        from services.file_onboarding import serialize_onboarding_job

        serialized = serialize_onboarding_job(job)
        result["status"] = serialized.get("status")
        result["current_step"] = serialized.get("current_step")
        result["error"] = serialized.get("error")
        step_summaries = {
            str(step.get("key") or ""): step.get("summary")
            for step in (serialized.get("steps") or [])
            if isinstance(step, dict)
        }
        result["steps"] = {
            key: value for key, value in step_summaries.items() if value is not None
        }
        if str(serialized.get("status")) in {"failed", "cancelled"}:
            result["success"] = False

    # 行级溯源回写（S1）/ 引文契约（P1-B）：**唯一实现**在
    # `services.row_evidence_contract.apply_row_evidence_contract()`，托管导入路径也调它
    # （2026-10-15：以前这里有一份内联实现，且托管路径完全没有，导致主路径上引文契约缺失）。
    # 校验是附加价值，失败不回滚已完成的接入。
    if row_evidence and str(result.get("status") or "") not in {"failed", "cancelled"}:
        from services.row_evidence_contract import apply_row_evidence_contract

        await apply_row_evidence_contract(
            db,
            project_id=int(project_id),
            datasource=datasource,
            file_path=str(file_path),
            result=result,
        )

    # 归一化工作簿登记为资料库产物（用户 2026-09-30 拍板）：它是「上传文件 → 平台归一化」的
    # 确定性产物，用户应能在资料库看到并下载，命名必须交代来源与目标。登记失败不影响导入结论。
    try:
        from services.ai_runtime.workspace_artifacts import (
            register_normalized_workbook_artifact,
        )

        verification_summary = verification if isinstance(verification, dict) else {}
        result["artifact"] = await register_normalized_workbook_artifact(
            db,
            project_id=int(project_id),
            # 与入库一致的那份文件（已去掉 `_row_evidence` 保留 Sheet），
            # 用户下载到的就是真正被导入的内容。
            file_path=str(ingest_path),
            source_file_name=str(
                config.get("template_source_file_name") or ""
            ),
            datasource_id=int(datasource.id),
            datasource_name=str(datasource.name or datasource_name or ""),
            source_object_key=str(source_object_key or ""),
            normalization_rule=str(verification_summary.get("rule") or ""),
            source_sheets=verification_summary.get("source_sheets"),
            target_sheets=verification_summary.get("target_sheets"),
            job_id=job_id,
            job_status=str(serialized.get("status") or ""),
            user_id=user_id,
        )
        await db.commit()
    except Exception as exc:  # 产物登记是附加价值，失败不能回滚已完成的接入
        logger.warning("[import_normalized_workbook] 产物登记失败: %s", exc)
        await db.rollback()
        result["artifact_registration_error"] = str(exc)
    return result
