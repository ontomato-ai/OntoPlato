"""模板化 Excel 确定性接入：模板生成 + 确定性布局解析（纯代码，不依赖 AI）。

模板格式：
- 每个数据 Sheet = 一张表，Sheet 名 = 表英文技术名
- 三行表头：第 1 行英文字段名 / 第 2 行字段类型 / 第 3 行中文字段注释
- 第 4 行起为数据
- 兼容单行表头（Navicat 风格）：第 1 行英文字段名，第 2 行起数据，类型按值域确定性推断
- 外键（可选）：若存在「_relationships」关系 Sheet 则解析外键，缺失不报错；关系也可后续经 AI 关系识别补充
- 主键**不在模板导入阶段按列名/列位置推断**：确定性导入只做结构解析 + 行物化，主键优先用
  声明的「主键列」。**2026-10-11 起补了"接入收尾的身份就绪"**：文件源行数据全量落库，所以
  可以做**全量唯一性扫描**，对"全量证明唯一"的表自动定稿主键候选（单列或小基数组合），
  已被映射引用（已进入建模/可能已发布）的表只报警不自动改（见 `services/source_identity_readiness.py`）。
"""
from __future__ import annotations

import re
from io import BytesIO
from typing import Any, Dict, List

from app.time_utils import utc_now_iso

# 说明/README/报告类 Sheet 名称模式：这些 Sheet 是给人看的，不落业务表。
# 2026-09-13 扩充「检查/校验/报告/清单/汇总/统计」——项目 109「数据质量检查」这类
# 中文检查报告表原先漏网，被当成数据表后以「字段名为空」的形式误报格式错误；
# 再补「口径/字典」——字段口径表、数据字典是来源依据，不是业务明细表。
DOCUMENT_SHEET_NAME_RE = re.compile(
    r"(readme|说明|简介|概述|目录|文档|指南|介绍|索引|帮助|help|guide|备注"
    r"|检查|校验|报告|清单|汇总|口径|字典)",
    re.IGNORECASE,
)

# 检查/报告类 Sheet 的内容特征：结果列（PASS/FAIL/通过…）+ 句子化说明列。
# 两个信号同时成立才算报告表，避免把带状态列的**真实数据表**误判为报告跳过。
_REPORT_RESULT_TOKENS = frozenset({
    "pass", "passed", "fail", "failed", "ok", "ng", "success", "succeeded",
    "warning", "通过", "不通过", "未通过", "合格", "不合格",
})

# 平台保留 Sheet（模板契约的一部分，不参与建表，也不参与格式校验）：
#   `_row_evidence` 行级溯源（S1/P1-B）。
# ⚠️ **只放这里放 `_row_evidence`**：`_relationships` 虽然也是保留 Sheet，但它有自己专门的
# FK 解析链路（`_build_deterministic_layout_decisions` 等），把它一起当"说明类 Sheet"跳过会
# 打断外键解析（2026-10-15 实测：4 条关系 Sheet 用例转红）。名字与
# `services/structure_normalization.py` 的常量保持一致（此处不能直接 import：会成环）。
_PLATFORM_RESERVED_SHEETS = frozenset({"_row_evidence"})

TEMPLATE_KINDS = {
    "standard": "三行表头模板（英文表头 / 字段类型 / 中文注释）",
    "simple": "单行表头模板（Navicat 兼容，类型自动按数据值域推断）",
    "two_row_header": "两行表头模板（英文表头 / 中文注释，类型按数据值域推断）",
}


def build_template_workbook(kind: str = "standard") -> bytes:
    """生成可下载的 Excel 模板文件，返回二进制内容。

    每个数据 Sheet 的第一列表头带一条**单元格备注**：说明「主键约定」——
    模板导入不猜主键，接入时按声明的「主键列」（默认第一列）取主键，
    把业务主键/唯一编号放在第一列最省事。备注写成 Excel 批注而不是多一个
    「使用说明」Sheet：说明类 Sheet 会被当成数据表候选，多一个 Sheet 反而添乱。
    """
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Font, PatternFill

    primary_key_note = Comment(
        "主键列（约定：放第一列）\n"
        "把每行的业务主键 / 唯一编号放在第一列（示例是 id）。\n"
        "平台导入时按接入弹框里声明的「主键列」取主键（默认第一列，可改或选不指定）；\n"
        "声明不等于校验：重复/空值会在接入后的数据质量里提示，不会在这里改写你的文件。",
        "DataGov 模板",
    )
    primary_key_note.width = 320
    primary_key_note.height = 130

    def mark_primary_key_column(ws) -> None:
        """给第一列表头挂上主键约定的批注（不写进单元格内容，避免污染字段名）。"""
        ws["A1"].comment = primary_key_note

    wb = Workbook()
    # 移除默认 Sheet
    wb.remove(wb.active)

    # 样式定义
    header_font = Font(name="微软雅黑", bold=True, size=11, color="FFFFFF")
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    comment_fill = PatternFill(start_color="D9E2F3", end_color="D9E2F3", fill_type="solid")
    type_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")
    wrap_align = Alignment(wrap_text=True, vertical="center")

    def write_row(ws, row_num, values, font=None, fill=None):
        for col_idx, val in enumerate(values, 1):
            cell = ws.cell(row=row_num, column=col_idx, value=val)
            if font:
                cell.font = font
            if fill:
                cell.fill = fill
            cell.alignment = wrap_align

    # 模板不再附带「使用说明」「_relationships」Sheet：格式规则已在接入弹框内展示，
    # 关系声明改为可选（存在才解析，缺失不报错），避免客户误以为必须保留这些 Sheet。
    if kind == "standard":
        # ── 数据 Sheet 示例：customer ──
        customer = wb.create_sheet("customer")
        customer.column_dimensions["A"].width = 12
        customer.column_dimensions["B"].width = 20
        customer.column_dimensions["C"].width = 16
        customer.column_dimensions["D"].width = 14
        customer.column_dimensions["E"].width = 14

        write_row(customer, 1, ["id", "customer_name", "region_code", "created_date", "is_vip"],
                  font=header_font, fill=header_fill)
        mark_primary_key_column(customer)
        write_row(customer, 2, ["int", "varchar(100)", "varchar(20)", "date", "boolean"],
                  fill=type_fill)
        write_row(customer, 3, ["客户ID", "客户名称", "所属区域编码", "创建日期", "是否VIP客户"],
                  fill=comment_fill)
        sample_data = [
            [1, "张三科技有限公司", "EAST", "2025-01-15", "是"],
            [2, "李四贸易有限公司", "WEST", "2025-02-20", "否"],
            [3, "王五实业集团", "EAST", "2025-03-10", "是"],
        ]
        for i, row in enumerate(sample_data, 4):
            write_row(customer, i, row)

        # ── 数据 Sheet 示例：order_item ──
        orders = wb.create_sheet("order_item")
        orders.column_dimensions["A"].width = 12
        orders.column_dimensions["B"].width = 14
        orders.column_dimensions["C"].width = 16
        orders.column_dimensions["D"].width = 14
        orders.column_dimensions["E"].width = 14

        write_row(orders, 1, ["id", "customer_id", "product_name", "quantity", "amount"],
                  font=header_font, fill=header_fill)
        mark_primary_key_column(orders)
        write_row(orders, 2, ["int", "int", "varchar(100)", "int", "decimal(18,2)"],
                  fill=type_fill)
        write_row(orders, 3, ["订单明细ID", "客户ID", "产品名称", "数量", "金额"],
                  fill=comment_fill)
        order_data = [
            [101, 1, "服务器主机", 2, "15000.00"],
            [102, 1, "防火墙设备", 1, "8000.00"],
            [103, 2, "交换机", 3, "4500.00"],
            [104, 3, "服务器主机", 1, "7500.00"],
        ]
        for i, row in enumerate(order_data, 4):
            write_row(orders, i, row)

    elif kind == "simple":
        # ── 单行表头（Navicat 风格）示例 ──
        simple = wb.create_sheet("simple_table")
        simple.column_dimensions["A"].width = 12
        simple.column_dimensions["B"].width = 20
        simple.column_dimensions["C"].width = 16
        simple.column_dimensions["D"].width = 14

        write_row(simple, 1, ["id", "name", "department", "salary"],
                  font=header_font, fill=header_fill)
        mark_primary_key_column(simple)
        sample_data = [
            [1, "张三", "技术部", 12000],
            [2, "李四", "市场部", 10000],
            [3, "王五", "技术部", 15000],
        ]
        for i, row in enumerate(sample_data, 2):
            write_row(simple, i, row)

    elif kind == "two_row_header":
        # ── 两行表头（数据库导出常见：第 1 行英文名 / 第 2 行中文注释 / 第 3 行起数据）示例 ──
        two_row = wb.create_sheet("example_table")
        two_row.column_dimensions["A"].width = 12
        two_row.column_dimensions["B"].width = 20
        two_row.column_dimensions["C"].width = 16
        two_row.column_dimensions["D"].width = 14

        write_row(two_row, 1, ["id", "name", "department", "salary"],
                  font=header_font, fill=header_fill)
        mark_primary_key_column(two_row)
        write_row(two_row, 2, ["编号", "姓名", "部门", "薪资"],
                  fill=comment_fill)
        sample_data = [
            [1, "张三", "技术部", 12000],
            [2, "李四", "市场部", 10000],
            [3, "王五", "技术部", 15000],
        ]
        for i, row in enumerate(sample_data, 3):
            write_row(two_row, i, row)

    # ── 表中文名 Sheet（可选，非必须）──
    # 表级中文注释必须有地方放：三行表头的第 3 行只表达**字段**中文名（表级信息写不进去），
    # 而本体对象的中文名（`TableSchema.table_comment` → 对象显示名）来自表级注释。
    # 两列即可：表名 = 数据 Sheet 的英文名，中文名 = 接入后的对象中文名。
    # 识别是按**表头**做的（`data_access_schema_refresh._parse_table_dictionary` 认
    # 「表名/表英文名」+「中文名/表中文名」），所以用户把这两列放进自己的「说明」Sheet 里同样生效。
    table_labels = {
        "standard": [("customer", "客户"), ("order_item", "订单明细")],
        "simple": [("simple_table", "示例表")],
        "two_row_header": [("example_table", "示例表")],
    }.get(kind, [])
    labels_sheet = wb.create_sheet("_tables")
    labels_sheet.column_dimensions["A"].width = 22
    labels_sheet.column_dimensions["B"].width = 26
    write_row(labels_sheet, 1, ["表名", "中文名"], font=header_font, fill=header_fill)
    write_row(
        labels_sheet, 2,
        ["（可选，非必须）逐行填「数据 Sheet 的英文名 + 表中文名」，接入后即成本体对象的中文名；不填或删除本 Sheet 不影响数据导入", ""],
        font=Font(name="微软雅黑", italic=True, size=9, color="808080"),
    )
    for label_row, (label_table, label_display) in enumerate(table_labels, 3):
        write_row(labels_sheet, label_row, [label_table, label_display])

    # ── 关系 Sheet（可选，非必须）──
    # 备注行写清楚「可选、非必须」：不填写或删除本 Sheet 不影响数据导入，
    # 只有需要声明表间外键关系时才按列填写。
    rel = wb.create_sheet("_relationships")
    rel.column_dimensions["A"].width = 18
    rel.column_dimensions["B"].width = 16
    rel.column_dimensions["C"].width = 18
    rel.column_dimensions["D"].width = 16
    rel.column_dimensions["E"].width = 18
    rel.column_dimensions["F"].width = 20
    write_row(rel, 1, ["原表", "原字段", "目标表", "目标字段", "关系中文名", "关系英文名"],
              font=header_font, fill=header_fill)
    # 备注行：把「可选」和「表名/字段名怎么填」一次说清楚。中文表头生成的
    # 技术字段名（field_<hash>）用户无从手写，所以关系 Sheet 允许直接填表头
    # 里的中文名，系统会按显示名反查到技术字段名。关系中文名是展示名（如「归属于」），
    # 关系英文名是英文业务谓词（如 belongs_to / led_by）；只填中文名时英文名自动兜底。
    write_row(rel, 2, ["（可选，非必须）声明表间外键：原表/目标表填 Sheet 名或表名，原字段/目标字段填表头里的字段名，中文或英文都会自动对应；关系中文名填展示名、关系英文名填英文业务谓词；不填或删除本 Sheet 不影响数据导入", "", "", "", "", ""],
              font=Font(name="微软雅黑", italic=True, size=9, color="808080"))

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _looks_like_report_rows(rows: List[List[Any]]) -> bool:
    """判断 Sheet 是否是「检查/报告清单」：结果列 + 句子化说明列同时成立。

    单看结果列（PASS/FAIL）不够——带状态列的真实数据表很常见；报告表的特征是
    同一个 Sheet 里还有一列是在写「人读的整句说明」，所以要求两个信号同时成立。
    结果列还必须是**封闭词表**（取值全在 PASS/FAIL/通过/不通过…里）：业务表的
    「评审结论」常带「有条件通过」这类词表外取值，不能因此丢掉整张业务表。
    """
    from services.data_access_schema_refresh import _first_scalar_text

    if len(rows) < 3:
        return False
    column_count = max((len(row or []) for row in rows), default=0)
    for column_index in range(column_count):
        values = [
            _first_scalar_text(row[column_index]).strip()
            for row in rows[1:]
            if column_index < len(row or [])
        ]
        values = [value for value in values if value]
        if len(values) < 2:
            continue
        # 结果列必须是**封闭的通过/失败词表**：真实业务表的「评审结论 / 检验结论 / 测试结论」
        # 也常常是 通过 / 有条件通过 / 不通过，旁边又都有一列整句「结论说明」。旧口径只看
        # 「≥50% 命中词表」，于是这类业务表整张被当报告跳过（军工样例的「技术评审记录」实测
        # 被跳过）。检查清单的结果列取值封闭在词表内，业务结论列通常还有词表外的取值。
        distinct_results = {value.casefold() for value in values}
        if not distinct_results or not distinct_results.issubset(_REPORT_RESULT_TOKENS):
            continue
        for other_index in range(column_count):
            if other_index == column_index:
                continue
            other_values = [
                _first_scalar_text(row[other_index]).strip()
                for row in rows[1:]
                if other_index < len(row or [])
            ]
            other_values = [value for value in other_values if value]
            if len(other_values) < 2:
                continue
            sentence_hits = sum(
                1
                for value in other_values
                if len(value) >= 12 and re.search(r"[\u4e00-\u9fff]", value)
            )
            if sentence_hits / len(other_values) >= 0.5:
                return True
    return False


def _document_sheet_reason(snapshot: Dict[str, Any]) -> str | None:
    """说明/报告类 Sheet 的跳过原因；是数据表则返回 None。"""
    sheet_name = str(snapshot.get("sheet_name") or "").strip()
    rows = snapshot.get("preview_rows") or []
    # 平台保留 Sheet（`_row_evidence` 行级溯源）**不是业务数据表**。
    # 新建数据源路径会先导出去掉保留 Sheet 的副本再校验；托管路径直接校验原文件，
    # 因此这里必须显式跳过——否则含 `_row_evidence` 的工作簿会被当数据表，
    # 按三行表头声明报 layout_mismatch 并**直接拒绝导入**（2026-10-15 真机实测）。
    # 注意**不要**把 `_relationships` 也放进来（它有专门的 FK 解析链路，跳过会打断外键解析）。
    if sheet_name in _PLATFORM_RESERVED_SHEETS:
        return f"Sheet 名「{sheet_name}」是平台保留 Sheet（行级溯源/关系事实），不作为业务数据表导入"
    if DOCUMENT_SHEET_NAME_RE.search(sheet_name):
        return f"Sheet 名「{sheet_name}」属于说明/报告类，不作为业务数据表导入"
    # 业务宽表常同时包含质检结论和长备注。明确的技术表头与逐行记录标识
    # 优先于结果列和说明列这两个弱信号。
    if rows:
        from services.data_access_schema_refresh import _first_scalar_text

        headers = [_first_scalar_text(value).strip().casefold() for value in rows[0]]
        if len(headers) >= 4 and len(set(headers)) == len(headers) and all(
            re.fullmatch(r'[a-z][a-z0-9_]*', header) for header in headers
        ):
            for index, header in enumerate(headers):
                if header != 'id' and not header.endswith(('_id', '_no', '_code')):
                    continue
                values = [_first_scalar_text(row[index]).strip() for row in rows[1:] if len(row) > index]
                if len(values) >= 3 and all(values) and len(set(values)) == len(values):
                    return None
    if _looks_like_report_rows(rows):
        return "内容呈现检查/报告清单特征（结果列 + 整句说明列），不作为业务数据表导入"
    return None


def _table_label_index(snapshots: List[Dict[str, Any]]) -> Dict[str, str]:
    """表中文名清单：`表名/中文名` 两列表头 → {归一化表名: 中文名}。

    识别是表头驱动的（`_parse_table_dictionary` 认「表名/表英文名」+「中文名/表中文名」），
    所以可选 Sheet `_tables`、以及用户自己的「说明」Sheet 里放这两列都算。
    中文名同时按「Sheet 名」和「中文名」两个键登记：数据 Sheet 用英文名或中文名都能对上。
    """
    from services.data_access_schema_refresh import (
        _normalized_source_name,
        _parse_table_dictionary,
    )

    labels: Dict[str, str] = {}
    for snapshot in snapshots:
        for mapping in _parse_table_dictionary(snapshot.get("preview_rows") or []):
            display_name = str(mapping.get("display_name") or "").strip()
            if not display_name:
                continue
            for key in (mapping.get("source_table_name"), display_name):
                normalized = _normalized_source_name(key)
                if normalized:
                    labels.setdefault(normalized, display_name)
    return labels


def _apply_table_labels(decisions: List[Dict[str, Any]], labels: Dict[str, str]) -> int:
    """把表中文名写到布局决策的 `display_name` / `table_comment`。

    这条链路的终点是 `TableSchema.table_comment`（`_build_file_connector_table_list`
    取 `decision["display_name"]`），1:1 直映再据此生成本体对象中文名。
    表名（技术名）不受影响：中文字段名/表名进 `table_name` 会被写入层直接拒掉。
    """
    from services.data_access_schema_refresh import _normalized_source_name

    applied = 0
    for decision in decisions:
        if not isinstance(decision, dict):
            continue
        for key in (
            decision.get("sheet_name"),
            decision.get("table_name"),
            decision.get("table_ref"),
            decision.get("source_table_name"),
        ):
            label = labels.get(_normalized_source_name(key))
            if label:
                decision["display_name"] = label
                decision["table_comment"] = label
                applied += 1
                break
    return applied


def _table_dictionary_reason(snapshot: Dict[str, Any]) -> str | None:
    """表中文名清单 Sheet 的跳过原因；不是清单则返回 None。"""
    from services.data_access_schema_refresh import _parse_table_dictionary

    rows = snapshot.get("preview_rows") or []
    if not _parse_table_dictionary(rows):
        return None
    sheet_name = str(snapshot.get("sheet_name") or "").strip()
    return (
        f"Sheet「{sheet_name}」是表中文名清单（表名/中文名），已按它给数据表补中文名，"
        "不作为业务数据表导入"
    )


def build_template_layout_plan(
    file_path: str,
    header_layout: Any = None,
) -> Dict[str, Any]:
    """模板布局计划：数据表决策 + 被跳过的说明/报告 Sheet（含原因）。

    跳过是**显式可见**的：接入报告会列出每个被跳过的 Sheet 与原因，避免用户
    以为「表少了一张」却无从判断。
    """
    from services.data_access_schema_refresh import (
        _build_auto_excel_layout_decisions_from_snapshots,
        load_sheet_snapshots,
        normalize_header_layout,
    )

    normalized_layout = normalize_header_layout(header_layout)
    # Template layout shares the same dispatch as regular file ingestion: CSV/TSV use delimited-text reads, .xls uses
    # pandas/xlrd, and only .xlsx/.xlsm enter openpyxl, so CSV is never sent to openpyxl.
    snapshots = load_sheet_snapshots(file_path)
    # 表中文名清单必须从**全量快照**（含说明类 Sheet）里读：若等说明类 Sheet 被过滤后
    # 再解析，把中文表名放进「说明」Sheet 的文件永远读不到——模板导入此前就是这样丢掉
    # 表级中文名的（Sheet 名里写不了中文注释，用户只能另开一个说明 Sheet）。
    table_labels = _table_label_index(snapshots)
    data_snapshots: List[Dict[str, Any]] = []
    skipped_sheets: List[Dict[str, str]] = []
    for snapshot in snapshots:
        # 表中文名清单优先判定：这类 Sheet 的内容**被采用了**，跳过原因要说清楚是"已采用"，
        # 否则用户看到「未识别为业务数据表」会以为中文名没生效。
        reason = _table_dictionary_reason(snapshot) or _document_sheet_reason(snapshot)
        if reason:
            skipped_sheets.append({
                "sheet_name": str(snapshot.get("sheet_name") or ""),
                "reason": reason,
            })
            continue
        data_snapshots.append(snapshot)

    decisions = _build_auto_excel_layout_decisions_from_snapshots(
        data_snapshots,
        header_layout=normalized_layout,
    )
    _apply_table_labels(decisions, table_labels)
    # 关系 Sheet / 字段字典 Sheet 由决策构建内部消化，这里补登为「未作为数据表导入」，
    # 让接入报告的 Sheet 覆盖清单与工作簿实际 Sheet 一一对齐。
    decided_sheets = {str(d.get("sheet_name") or "") for d in decisions}
    skipped_names = {item["sheet_name"] for item in skipped_sheets}
    for snapshot in snapshots:
        name = str(snapshot.get("sheet_name") or "")
        if name in decided_sheets or name in skipped_names:
            continue
        skipped_sheets.append({
            "sheet_name": name,
            "reason": "未识别为业务数据表（说明/关系/字典类，或缺少可用表头列）",
        })
    return {
        # 归一化后的声明（dict）或 "auto"：落库/回显都用这一个值
        "layout": normalized_layout or "auto",
        "layout_label": layout_label(normalized_layout),
        "decisions": decisions,
        "skipped_sheets": skipped_sheets,
    }


def _build_deterministic_layout_decisions(
    file_path: str,
    header_layout: Any = None,
) -> List[Dict[str, Any]]:
    """构建确定性布局决策：按声明的表头类型解析，未声明时回退自动识别。

    主键不在这里推断：确定性模板导入只做结构解析 + 行物化，主键由用户在
    接入后经文件型数据源主键编辑手动指定。
    """
    return build_template_layout_plan(file_path, header_layout=header_layout)["decisions"]


def _build_template_preview(decisions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """把布局决策转成前端可展示的预览（表 / 字段 / 外键）。"""
    tables: List[Dict[str, Any]] = []
    for decision in decisions:
        fields = []
        for column in (decision.get("columns") or []):
            if not isinstance(column, dict):
                continue
            fields.append({
                "name": column.get("name"),
                "type": column.get("type") or "string",
                "display_name": str(
                    column.get("display_name")
                    or column.get("semantic_name")
                    or column.get("comment")
                    or column.get("name")
                    or ""
                ),
            })
        tables.append({
            "table_name": decision.get("table_name"),
            "sheet_name": decision.get("sheet_name"),
            "display_name": str(decision.get("display_name") or decision.get("sheet_name") or decision.get("table_name") or ""),
            "fields": fields,
            "foreign_keys": list(decision.get("foreign_keys") or []),
        })
    return {
        "table_count": len(tables),
        "tables": tables,
    }


def _declared_layout_issues(
    *,
    sheet_name: str,
    rows: List[List[Any]],
    declaration: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """声明的表头结构自检：声明与该行实际内容明显不符时直接报错。

    为什么需要：声明式解析不再猜表头，但如果用户把行角色选错（例如把数据行声明成
    「中文名行」），那一行会被当注释吃掉——静默丢一行数据比报错严重得多。这里只
    校验「声明自身的假设是否成立」，不重新推断表头结构。
    """
    from services.data_access_schema_refresh import (
        _first_scalar_text,
        _looks_like_data_value,
        _looks_like_type_token,
        _non_empty_values,
        _row_ratio,
    )

    issues: List[Dict[str, Any]] = []

    def row_at(row_number: int) -> List[Any]:
        index = row_number - 1
        return list(rows[index]) if 0 <= index < len(rows) else []

    header_row = int(declaration["header_row"])
    header_values = row_at(header_row)
    if _row_ratio(header_values, _looks_like_data_value) >= 0.6:
        issues.append({
            "severity": "error", "code": "layout_mismatch",
            "sheet_name": sheet_name, "row": header_row, "column": None,
            "message": (
                f"Sheet「{sheet_name}」第 {header_row} 行看起来是数据行，但你把它声明成了"
                "「字段名行」，请核对每行的角色是否与文件一致。"
            ),
        })

    display_row = declaration.get("display_row")
    if display_row:
        display_values = row_at(int(display_row))
        if _non_empty_values(display_values) and _row_ratio(display_values, _looks_like_data_value) >= 0.5:
            issues.append({
                "severity": "error", "code": "layout_mismatch",
                "sheet_name": sheet_name, "row": int(display_row), "column": None,
                "message": (
                    f"Sheet「{sheet_name}」第 {int(display_row)} 行看起来是数据行，但你把它声明成了"
                    "「中文名行」，这一行会被当作字段注释而丢弃，请核对每行的角色。"
                ),
            })

    type_row = declaration.get("type_row")
    if type_row:
        type_values = row_at(int(type_row))
        non_empty_types = _non_empty_values(type_values)
        type_like = sum(1 for value in non_empty_types if _looks_like_type_token(value))
        if non_empty_types and not type_like and _row_ratio(type_values, _looks_like_data_value) >= 0.5:
            issues.append({
                "severity": "error", "code": "layout_mismatch",
                "sheet_name": sheet_name, "row": int(type_row), "column": None,
                "message": (
                    f"Sheet「{sheet_name}」第 {int(type_row)} 行既不像字段类型（int/varchar/…）"
                    "又像数据行，但你把它声明成了「字段类型行」，请核对每行的角色。"
                ),
            })

    # 声明的主键列必须真的存在且该列表头非空——否则主键会静默落空，
    # 用户以为「指定了主键」，1:1 直映却生成不出身份规则。
    primary_key_column = declaration.get("primary_key_column")
    if primary_key_column:
        column_number = int(primary_key_column)
        header_values = row_at(header_row)
        header_text = (
            _first_scalar_text(header_values[column_number - 1])
            if 0 <= column_number - 1 < len(header_values)
            else ""
        )
        if not header_text:
            issues.append({
                "severity": "error", "code": "primary_key_column_missing",
                "sheet_name": sheet_name, "row": header_row, "column": column_number,
                "message": (
                    f"Sheet「{sheet_name}」声明主键在第 {column_number} 列，但该列"
                    + ("超出表宽" if column_number > len(header_values) else "表头是空的")
                    + f"（本 Sheet 共 {len(header_values)} 列），请重新选择主键列。"
                ),
            })
    return issues


def validate_template_format(file_path: str, header_layout: Any = None) -> Dict[str, Any]:
    """确定性格式预检：返回 {valid, issues, preview, layout, skipped_sheets}。

    只做结构级校验（Sheet 命名 / 表头 / 类型行 / 外键引用），
    不做全量数据扫描，保证大文件也能秒级返回。全量行级校验交给后台导入阶段。

    ``header_layout`` 是用户在模板导入时声明的表头类型；声明后校验也按声明取表头行，
    与导入解析保持同一口径（否则会出现「校验说没问题、导入解析错行」的错位）。
    """
    from services.data_access_schema_refresh import (
        _first_scalar_text,
        _looks_like_type_token,
        _row_ratio,
        normalize_header_layout,
    )

    # 只读一次有界快照，同时供布局决策与结构校验复用，避免大文件被反复流式解析
    try:
        from services.file_onboarding import _read_workbook_snapshots

        snapshots, _material = _read_workbook_snapshots(file_path, include_material=False)
    except Exception:  # 快照读取失败不阻断预检，仅跳过需要原始行的校验项
        snapshots = []

    plan = build_template_layout_plan(file_path, header_layout=header_layout)
    decisions = plan["decisions"]
    declaration = normalize_header_layout(header_layout)
    layout_label_text = plan["layout_label"]
    issues: List[Dict[str, Any]] = []
    # 说明/报告类 Sheet 被跳过时，以 warning 形式显式登记：用户能在接入报告里看到
    # 「哪张表没进来、为什么」，而不是自己数表发现少了一张。
    for skipped in plan["skipped_sheets"]:
        issues.append({
            "severity": "warning",
            "code": "sheet_skipped",
            "sheet_name": skipped.get("sheet_name"),
            "row": None,
            "column": None,
            "message": f"Sheet「{skipped.get('sheet_name')}」未作为数据表导入：{skipped.get('reason')}",
        })
    if not decisions:
        return {
            "valid": False,
            "layout": plan["layout"],
            "layout_label": layout_label_text,
            "skipped_sheets": plan["skipped_sheets"],
            "issues": issues + [{
                "severity": "error",
                "code": "no_data_sheet",
                "sheet_name": None,
                "row": None,
                "column": None,
                "message": "工作簿里没有可导入的数据 Sheet：每个数据 Sheet = 一张表，Sheet 名用英文技术名（如 customer、order_item）。",
            }],
            "preview": None,
        }

    # 复用上方已读取的 snapshots，避免二次解析
    rows_by_sheet = {
        str(item.get("sheet_name") or "").strip(): item.get("preview_rows") or []
        for item in snapshots
    }

    table_names = {str(d.get("table_name") or "").casefold() for d in decisions}
    field_names_by_table = {
        str(d.get("table_name") or "").casefold(): {
            str(c.get("name") or "").casefold()
            for c in (d.get("columns") or [])
            if isinstance(c, dict) and c.get("name")
        }
        for d in decisions
    }
    # 表头行是推断出来的时候要在报错里说清楚，避免把「推断的行号」当事实抛给用户
    header_hint = "" if declaration else "（表头行由系统按内容推断；若不对，请在模板导入里声明每行的角色）"

    for decision in decisions:
        sheet_name = str(decision.get("sheet_name") or "")
        table_name = str(decision.get("table_name") or "")
        rows = rows_by_sheet.get(sheet_name, [])
        try:
            header_row = int(decision.get("header_row") or 1)
        except (TypeError, ValueError):
            header_row = 1
        columns = [c for c in (decision.get("columns") or []) if isinstance(c, dict)]

        # 1. 表头行：字段名空 / 重复
        header_values = rows[header_row - 1] if 0 <= header_row - 1 < len(rows) else []
        seen_names: Dict[str, int] = {}
        for col_index, raw in enumerate(header_values):
            text = _first_scalar_text(raw).strip()
            physical_col = col_index + 1
            if not text:
                # 该列在表头下面一行数据都没有 → 是尾部空列/间隔列，不是漏填字段名。
                # （报告类 Sheet 的「说明」列旁边常带这种空列，误报过一次。）
                if not _column_has_data(rows, header_row, col_index):
                    continue
                issues.append({
                    "severity": "error", "code": "empty_field_name",
                    "sheet_name": sheet_name, "row": header_row, "column": physical_col,
                    "message": (
                        f"Sheet「{sheet_name}」表头第 {header_row} 行第 {physical_col} 列"
                        f"字段名为空，请填写英文字段名。{header_hint}"
                    ),
                })
                continue
            key = text.casefold()
            if key in seen_names:
                issues.append({
                    "severity": "error", "code": "duplicate_field_name",
                    "sheet_name": sheet_name, "row": header_row, "column": physical_col,
                    "message": (
                        f"Sheet「{sheet_name}」字段名「{text}」在第 {header_row} 行第 "
                        f"{seen_names[key]} 列与第 {physical_col} 列重复。"
                    ),
                })
            else:
                seen_names[key] = physical_col

        # 1.5 声明式表头结构自检：行角色选错时明确报错，而不是静默吃掉数据行
        if declaration:
            issues.extend(_declared_layout_issues(
                sheet_name=sheet_name,
                rows=rows,
                declaration=declaration,
            ))

        # 2. 类型行：声明式按声明的类型行取，自动识别仍看表头下一行
        type_row_index = int(declaration["type_row"]) if declaration and declaration.get("type_row") else header_row + 1
        type_values = rows[type_row_index - 1] if type_row_index - 1 < len(rows) else []
        has_type_row = bool(type_values) and _row_ratio(type_values, _looks_like_type_token) >= 0.5
        if has_type_row:
            for col_index, raw in enumerate(type_values):
                text = _first_scalar_text(raw).strip()
                if not text:
                    continue  # 类型单元格留空 → 由数据值域推断，不算错误
                if not _looks_like_type_token(text):
                    issues.append({
                        "severity": "error", "code": "invalid_type_token",
                        "sheet_name": sheet_name, "row": type_row_index, "column": col_index + 1,
                        "message": (
                            f"Sheet「{sheet_name}」第 {type_row_index} 行第 {col_index + 1} 列"
                            f"类型「{text}」不合法，应为 int/bigint/varchar/text/double/"
                            f"decimal/float/date/datetime/boolean 之一。{header_hint}"
                        ),
                    })

        # 3. 外键引用校验
        for fk in (decision.get("foreign_keys") or []):
            ref_table = str(fk.get("referenced_table") or fk.get("target_table") or "").casefold()
            ref_column = str(fk.get("referenced_column") or fk.get("target_column") or "").casefold()
            if ref_table and ref_table not in table_names:
                issues.append({
                    "severity": "error", "code": "fk_table_missing",
                    "sheet_name": sheet_name, "row": None, "column": None,
                    "message": f"关系 Sheet 引用的目标表「{fk.get('referenced_table')}」不存在。",
                })
            elif ref_column and ref_table in field_names_by_table and ref_column not in field_names_by_table[ref_table]:
                issues.append({
                    "severity": "error", "code": "fk_field_missing",
                    "sheet_name": sheet_name, "row": None, "column": None,
                    "message": f"关系 Sheet 引用的目标字段「{fk.get('referenced_table')}.{fk.get('referenced_column')}」不存在。",
                })

    preview = _build_template_preview(decisions)
    valid = not any(item.get("severity") == "error" for item in issues)
    return {
        "valid": valid,
        "layout": plan["layout"],
        "layout_label": layout_label_text,
        "skipped_sheets": plan["skipped_sheets"],
        "issues": issues,
        "preview": preview,
    }


def layout_label(layout: Any) -> str:
    """把表头声明渲染成给用户看的一句话。"""
    from services.data_access_schema_refresh import normalize_layout_declaration

    try:
        declaration = normalize_layout_declaration(layout)
    except ValueError:
        declaration = None
    if not declaration:
        return "自动识别表头（未声明表头结构）"
    parts = [f"第 {declaration['header_row']} 行字段名"]
    if declaration.get("type_row"):
        parts.append(f"第 {declaration['type_row']} 行字段类型")
    if declaration.get("display_row"):
        parts.append(f"第 {declaration['display_row']} 行中文名")
    parts.append(f"数据从第 {declaration['data_start_row']} 行开始")
    return " · ".join(parts)


def suggest_template_layout(file_path: str) -> Dict[str, Any]:
    """按内容给出**推荐**表头结构（用户需核对确认，不是最终事实）。

    多 Sheet 取多数表决：同一文件的各数据 Sheet 通常布局一致，取出现次数最多的
    那一种作为推荐值，并把每个 Sheet 的推断结果一并返回便于核对。同时返回首个
    数据 Sheet 的前几行原文，用户在界面上直接看行内容就能判断，不必先下载模板。
    """
    from services.data_access_schema_refresh import (
        _first_scalar_text,
        detect_excel_header_layout,
        detect_template_type_row,
        load_sheet_snapshots,
    )

    snapshots = load_sheet_snapshots(file_path)
    sheets: List[Dict[str, Any]] = []
    counted: Dict[tuple, int] = {}
    captured_rows: Dict[str, List[List[Any]]] = {}
    for snapshot in snapshots:
        sheet_name = str(snapshot.get("sheet_name") or "")
        rows = snapshot.get("preview_rows") or []
        if _document_sheet_reason(snapshot):
            continue
        if not any(_first_scalar_text(cell) for row in rows for cell in (row or [])):
            continue
        header_row, data_start_row, display_row = detect_excel_header_layout(rows)
        type_row, data_start_row = detect_template_type_row(
            rows,
            header_row=header_row,
            data_start_row=data_start_row,
            display_row=display_row,
        )
        key = (header_row, display_row, type_row, data_start_row)
        counted[key] = counted.get(key, 0) + 1
        captured_rows.setdefault(sheet_name, rows)
        sheets.append({
            "sheet_name": sheet_name,
            "row_count": snapshot.get("row_count"),
            "header_row": header_row,
            "display_row": display_row,
            "type_row": type_row,
            "data_start_row": data_start_row,
        })

    if not counted:
        return {
            "suggested": None,
            "suggested_label": "",
            "sheet_count": 0,
            "consistent": True,
            "sheets": [],
            "preview": None,
            "reason": "没有可识别的数据 Sheet，请确认文件内容",
        }

    best_key = max(counted.items(), key=lambda item: item[1])[0]
    header_row, display_row, type_row, data_start_row = best_key
    declaration = {
        "header_row": header_row,
        "display_row": display_row,
        "type_row": type_row,
        "data_start_row": data_start_row,
    }
    preview_sheet_name = str(sheets[0]["sheet_name"])
    # 前 8 行原文：界面要能同时展示「表头几行 + 头几行数据」，用户不用下载模板对照
    preview_rows = [
        [_first_scalar_text(cell) for cell in (row or [])]
        for row in (captured_rows.get(preview_sheet_name) or [])[:8]
    ]
    consistent = len(counted) == 1
    return {
        "suggested": declaration,
        "suggested_label": layout_label(declaration),
        "sheet_count": len(sheets),
        "consistent": consistent,
        "sheets": sheets,
        "preview": {"sheet_name": preview_sheet_name, "rows": preview_rows},
        "reason": (
            f"{len(sheets)} 个数据 Sheet 结构一致"
            if consistent
            else f"{len(sheets)} 个数据 Sheet 出现 {len(counted)} 种结构，推荐值取多数，请核对各 Sheet 是否一致"
        ),
    }


def _column_has_data(rows: List[List[Any]], header_row: int, column_index: int) -> bool:
    """表头行之后该物理列是否存在任何非空单元格。"""
    from services.data_access_schema_refresh import _first_scalar_text

    for row in rows[header_row:]:
        if column_index >= len(row or []):
            continue
        if _first_scalar_text(row[column_index]).strip():
            return True
    return False


async def run_template_ingestion(
    db,
    *,
    project_id: int,
    datasource_id: int,
) -> Dict[str, Any]:
    """模板模式确定性接入：解析 → 写结构 → 行物化（无 AI、无决策暂停）。

    步骤：
    1. 解析数据源配置文件路径
    2. 构建确定性布局决策（复用自动检测 + 模板主键）
    3. 调用确定性的 adapter_analyze_structure 写入表结构
    4. 调用 adapter_materialize_file_rows 提交全量行物化

    Returns:
        {"success": bool, "tables": [...], "summary": {...}, "message": str}
    """
    from pathlib import Path

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models import DataSource

    from services.file_storage import file_storage
    from services.tools.adapters.data_access import (
        adapter_analyze_structure,
        adapter_materialize_file_rows,
    )

    # 加载数据源
    result = await db.execute(
        select(DataSource).where(
            DataSource.id == int(datasource_id),
            DataSource.project_id == int(project_id),
        )
    )
    datasource = result.scalar_one_or_none()
    if datasource is None:
        return {
            "success": False,
            "error": f"数据源不存在：{datasource_id}",
        }

    # 解析文件路径
    config = dict(datasource.config or {})
    configured = str(config.get("file_path") or config.get("object_key") or "").strip()
    if not configured:
        return {"success": False, "error": "数据源缺少文件路径配置"}
    file_path = Path(configured)
    if not file_path.is_absolute():
        file_path = file_storage.base_path / file_path
    if not file_path.is_file():
        return {"success": False, "error": f"数据源文件不存在：{file_path}"}

    file_path_str = str(file_path)

    # 步骤 1: 构建确定性布局决策（按数据源上声明的表头类型；未声明则自动识别）
    header_layout = config.get("template_layout")
    try:
        plan = build_template_layout_plan(file_path_str, header_layout=header_layout)
        layout_decisions = plan["decisions"]
    except Exception as exc:
        return {
            "success": False,
            "error": f"模板解析失败：{exc}",
        }

    if not layout_decisions:
        return {
            "success": False,
            "error": "模板解析未产出任何表结构",
            "skipped_sheets": plan["skipped_sheets"],
        }

    # 步骤 2: 写入表结构（延迟行导入，先写 Schema）
    try:
        struct_result, _status, struct_success = await adapter_analyze_structure(
            db,
            payload={
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
                "layout_plan": layout_decisions,
                "defer_row_import": True,
                "force_refresh": True,
            },
            conversation=None,
        )
    except Exception as exc:
        return {
            "success": False,
            "error": f"结构写入失败：{exc}",
        }

    if not struct_success or not isinstance(struct_result, dict):
        error = (struct_result or {}).get("error") if isinstance(struct_result, dict) else str(struct_result)
        return {
            "success": False,
            "error": f"结构写入未完成：{error}",
        }

    # 更新数据源配置标记（模板模式，跳过 AI 语义步骤）
    datasource.config = {
        **config,
        "ingestion_status": "template_deterministic",
        "template_parse_at": utc_now_iso(),
        "template_layout": plan["layout"],
        # 接入报告要能看到「哪些 Sheet 没进来、为什么」，否则用户只能自己数表
        "template_skipped_sheets": plan["skipped_sheets"],
    }
    await db.commit()

    # 步骤 3: 提交全量文件行物化（后台执行）
    try:
        row_result, _row_status, row_success = await adapter_materialize_file_rows(
            db,
            payload={
                "project_id": int(project_id),
                "datasource_id": int(datasource_id),
            },
            conversation=None,
        )
    except Exception as exc:
        return {
            "success": True,
            "warning": f"表结构已写入，数据行入库提交异常：{exc}",
            "tables_total": struct_result.get("tables_total"),
            "tables": [
                {"table_name": t.get("table_name"), "table_ref": t.get("table_ref")}
                for t in (struct_result.get("tables") or [])
            ],
        }

    return {
        "success": True,
        "tables_total": struct_result.get("tables_total"),
        "storage_mode": struct_result.get("storage_mode"),
        "layout": plan["layout"],
        "skipped_sheets": plan["skipped_sheets"],
        "tables": [
            {"table_name": t.get("table_name"), "table_ref": t.get("table_ref")}
            for t in (struct_result.get("tables") or [])
        ],
        "row_ingestion": {
            "queued": True,
            "task_id": row_result.get("task_id") if isinstance(row_result, dict) else None,
            "message": row_result.get("message") if isinstance(row_result, dict) else "已提交后台全量文件数据行入库",
        } if (isinstance(row_result, dict) and row_success) else None,
        "message": "模板解析完成，表结构与数据行入库已提交",
    }