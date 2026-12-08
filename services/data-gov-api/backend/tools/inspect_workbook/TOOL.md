# 检查工作簿结构

一次调用看清一个工作簿（`.xlsx` 多 Sheet，或 `.csv`/`.tsv` 单表——表名取文件名）：
Sheet 清单、每张 Sheet 的表头候选、前几行原文、说明/报告类判定、以及一份**推荐**的表头结构声明。用于判断工作表能否直接逐表导入，以及是否需要先整理或按模板核对。

## 何时使用

- 需要一次检查上传工作簿的 Sheet 清单、字段与样例时使用。混合布局可在工作区用脚本进一步分析。
- 需要判断某个 Sheet 到底是数据表还是说明/报告页时。
- 需要知道"表头在第几行、数据从第几行开始"的推荐值时。

## 输入

- `file_path` 可直接使用聊天附件的 `file_context.readable_files[].read_path`，例如
  `/inputs/turn_attachments/<轮次>/电商数据.xlsx`。也可读取当前会话的 `uploads/` 或 `outputs/` 文件。
- `template_kind`：可选（`standard` / `simple` / `two_row_header`）：把对应格式的参考模板
  **生成到工作区 `outputs/`** 并返回 `reference_template_path`，供你照着填。

## 没有工作簿时也能拿模板契约（2026-09-21）

- **不传 `file_path`**：只返回 `template`（模板格式契约：四行表头约定、`_relationships`
  Sheet、说明类 Sheet 保留规则、`reference_templates`）与 `next_step`，不解析任何文件。
  从零造一份模板工作簿（例如要给 staging 数据源补结构/灌数据）时，先调这一次拿契约。
- **传 `template_kind`**：平台生成参考模板到 `outputs/参考模板-<kind>.xlsx` 并返回该路径，
  用沙箱脚本按契约填内容即可（数据从第 4 行开始）。

## 输出

- `sheets[]`：每个 Sheet 的 `row_count`、`column_count`、`non_empty_cells`、
  `header_row`、`data_start_row`、`display_row`、`type_row`、`looks_like`
  （`data_table` / `document_or_report` / `empty`）、判定 `reason`、`first_rows`。
- `data_table_sheets` / `document_or_report_sheets`：分类结果。
- `suggested_layout` + `suggested_layout_label`：推荐的表头结构声明（**待核对**，
  不是事实；多 Sheet 取多数）。
- `template`：模板格式契约（表头行约定、`_relationships` Sheet、保留说明 Sheet 的规则、
  可下载的参考模板）。
- `next_step`：下一步该做什么。

## 约束

- 本工具只读：不写结构、不登记数据源、不修改任何业务状态。
- 推荐值来自内容推断，须结合 `first_rows` 核对。单行表头规整表可按本轮授权逐表导入。用户要求填写手工导入模板时，按模板约定填写交付件。推荐值本身不代表用户确认。
- 工具返回的是有界快照（每个 Sheet 前若干行）；不要据此声称已经完整校验了全量数据。
