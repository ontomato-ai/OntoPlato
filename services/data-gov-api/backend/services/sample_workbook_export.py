"""把造数生成结果导出成「三行表头模板工作簿」（S2，2026-10-14 拍板）。

口径：AI 写数据源统一走「内容生产 → 三行表头模板工作簿 → 用户确认 → 归一化工作簿导入 →
文件型数据源」。造数**不再直接写库**：生成器照旧构造结构（fan-out / 引用闭环 / 身份唯一 /
约束满足），本模块只把结果序列化成模板工作簿，落库交给导入链路
（无损校验 + 格式校验 + 行准入 + 行物化）。

模板约定（与 `services/structure_normalization.template_contract()` 同一份事实源）：
第 1 行字段名、第 2 行中文名、第 3 行类型、第 4 行起数据；表间关系可选写进
`_relationships` 保留 Sheet。
"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from services.structure_normalization import (
    ONTOLOGY_BINDING_COLUMNS,
    ONTOLOGY_BINDING_SHEET_NAME,
    RELATIONSHIP_SHEET_NAME,
    ROW_EVIDENCE_SHEET_NAME,
    TEMPLATE_LAYOUT_DECLARATION,
)

#: 本体/生成器类型 → 模板第 3 行的合法类型
_TEMPLATE_TYPE_MAP = {
    "string": "varchar",
    "str": "varchar",
    "varchar": "varchar",
    "text": "text",
    "int": "int",
    "integer": "int",
    "bigint": "bigint",
    "double": "double",
    "float": "double",
    "decimal": "decimal",
    "number": "double",
    "boolean": "boolean",
    "bool": "boolean",
    "date": "date",
    "datetime": "datetime",
    "timestamp": "datetime",
}

RESERVED_SHEET_NAMES = (RELATIONSHIP_SHEET_NAME, ROW_EVIDENCE_SHEET_NAME)

#: 表中文名清单 Sheet（平台识别的辅助说明 Sheet 名，见 `data_access_schema_refresh.TABLE_LABEL_SHEET_NAME_RE`）。
#: ⚠️ 2026-10-15（用户：「AI 造的数出来没有注释用户也看不懂」）：三行表头的第 2 行只表达**字段**中文名，
#: **表级中文注释没有地方放**（`template_excel` 的注释已写死这一事实）；导入端只认「表名/中文名」清单 Sheet
#: （`_parse_table_dictionary` → `TableSchema.table_comment` → 本体对象显示名）。所以造数导出的工作簿
#: **必须**带这一份清单，否则导入后表没有中文注释、对象显示名只能是技术名。
TABLE_LABEL_SHEET_NAME = "_tables"
TABLE_LABEL_HEADERS = ("表名", "中文名")


def template_type_for(data_type: Any) -> str:
    """把本体类型映射成模板类型（未知类型按文本处理，不阻断导出）。"""

    return _TEMPLATE_TYPE_MAP.get(str(data_type or "").strip().casefold(), "varchar")


def _cell_value(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return value


def export_generated_tables_to_workbook(
    tables: list[dict[str, Any]],
    *,
    file_path: str | Path,
    relationships: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """把生成结果写成模板工作簿，返回导出摘要。

    - `tables`：`generate_preview()` / `iter_generated_blocks()` 形态（`table_name` /
      `display_name` / `columns[{name,display_name,data_type}]` / `rows[{字段: 值}]`）；
    - `file_path`：目标工作区路径（产出目录）。父目录自动创建；
    - `relationships`（可选）：`{source_table, source_field, target_table, target_field, relationship_name}`，
      写进 `_relationships` 保留 Sheet（供导入时声明外键；不传就不写）。

    没有任何可导出的表时抛 `ValueError`——调用方应先在计划里给出 `roots`/`scope`。
    """

    target = Path(str(file_path))
    if target.suffix.lower() not in {".xlsx", ".xlsm"}:
        raise ValueError("导出模板工作簿只支持 .xlsx 路径")
    target.parent.mkdir(parents=True, exist_ok=True)

    workbook = Workbook()
    workbook.remove(workbook.active)
    sheets: list[dict[str, Any]] = []
    total_rows = 0
    for table in tables or []:
        if not isinstance(table, dict):
            continue
        name = str(table.get("table_name") or "").strip()
        if not name:
            continue
        if name in RESERVED_SHEET_NAMES or name.startswith("说明_") or name == TABLE_LABEL_SHEET_NAME:
            raise ValueError(
                f"表名 {name} 与平台保留 Sheet 同名：请改对象标识（保留名："
                + "、".join((*RESERVED_SHEET_NAMES, TABLE_LABEL_SHEET_NAME, "说明_*"))
                + "）"
            )
        columns = [item for item in (table.get("columns") or []) if isinstance(item, dict)]
        if not columns:
            raise ValueError(f"表 {name} 没有可导出的字段（先确认本体属性已定义）")
        sheet = workbook.create_sheet(name[:31])
        sheet.append([str(item.get("name") or "") for item in columns])
        sheet.append([
            str(item.get("display_name") or item.get("name") or "") for item in columns
        ])
        sheet.append([template_type_for(item.get("data_type")) for item in columns])
        rows = [row for row in (table.get("rows") or []) if isinstance(row, dict)]
        for row in rows:
            sheet.append([_cell_value(row.get(item.get("name"))) for item in columns])
        total_rows += len(rows)
        sheets.append({
            "table_name": name,
            "display_name": str(table.get("display_name") or name),
            "column_count": len(columns),
            "row_count": len(rows),
        })

    if not sheets:
        raise ValueError("没有可导出的表：生成结果为空，请先确认 roots / scope")

    # 表中文名清单（`_tables`：表名/中文名）：平台识别的辅助说明 Sheet，导入时按它把中文名写到
    # `TableSchema.table_comment`（→ 本体对象显示名）。**必写**，否则导入后表/对象没有中文注释。
    label_sheet = workbook.create_sheet(TABLE_LABEL_SHEET_NAME)
    label_sheet.append(list(TABLE_LABEL_HEADERS))
    for item in sheets:
        label_sheet.append([item["table_name"], item["display_name"]])

    # 本体绑定保留 Sheet（`_ontology_binding`，2026-10-15 用户：「造数是否应该和本体模型匹配？不然又得处理一次」）：
    # 造数是按某个本体修订生成的，**表=对象、列=属性**是确定事实 ⇒ 随工作簿带出来，
    # 导入后按它一次性把属性来源绑到这份数据源（`rebind_attribute_source` / `save_ontology_field_mappings`），
    # 不用用户再手工映射、也不用靠名字猜。导入侧识别该 Sheet 且**不建表**。
    binding_sheet = workbook.create_sheet(ONTOLOGY_BINDING_SHEET_NAME)
    binding_sheet.append(list(ONTOLOGY_BINDING_COLUMNS))
    binding_rows = 0
    for table in tables or []:
        if not isinstance(table, dict):
            continue
        table_name = str(table.get("table_name") or "").strip()
        if not table_name:
            continue
        entity_name = str(table.get("display_name") or table_name).strip()
        for column in table.get("columns") or []:
            if not isinstance(column, dict):
                continue
            column_name = str(column.get("name") or "").strip()
            if not column_name:
                continue
            binding_sheet.append([
                table_name,
                table_name,                       # 对象键：`generate_preview` 的表名就是 entity_key
                entity_name,                      # 对象中文名
                column_name,                      # 列名：属性键（name_en）
                column_name,
                str(column.get("display_name") or column_name).strip(),
                template_type_for(column.get("data_type")),
                "是" if column.get("is_identity") else "",
            ])
            binding_rows += 1

    relationship_count = 0
    if relationships:
        # 关系辅助说明 Sheet：导入端 `_parse_relationship_sheet` 认「原表 / 原字段 / 目标表 / 目标字段 /
        # 关系中文名」（见 `data_access_schema_refresh._looks_like_relationship_sheet`），
        # 按它把关系的中文名与连接字段带进平台（否则导入后关系只有技术标识、用户看不懂）。
        relation_sheet = workbook.create_sheet(RELATIONSHIP_SHEET_NAME)
        relation_sheet.append(["原表", "原字段", "目标表", "目标字段", "关系中文名"])
        for item in relationships:
            if not isinstance(item, dict):
                continue
            relation_sheet.append([
                str(item.get("source_table") or ""),
                str(item.get("source_field") or item.get("source_column") or ""),
                str(item.get("target_table") or item.get("referenced_table") or ""),
                str(item.get("target_field") or item.get("target_column") or item.get("referenced_column") or ""),
                str(item.get("relationship_name") or item.get("name") or item.get("edge_name") or ""),
            ])
            relationship_count += 1

    workbook.save(str(target))
    return {
        "file_path": str(target),
        "layout": dict(TEMPLATE_LAYOUT_DECLARATION),
        "table_count": len(sheets),
        "row_count": total_rows,
        "relationship_count": relationship_count,
        "table_label_count": len(sheets),
        "ontology_binding_count": binding_rows,
        "sheets": sheets,
        "sheet_names": [item["table_name"] for item in sheets]
        + [TABLE_LABEL_SHEET_NAME, ONTOLOGY_BINDING_SHEET_NAME]
        + ([RELATIONSHIP_SHEET_NAME] if relationship_count else []),
    }
