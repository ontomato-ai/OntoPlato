---
name: ontoplato-gewu-import
description: 在格物工作台把任意可读文件交给 Agent 自己写代码解析，统一整理成标准 Excel 表格，再经 import-file 接入为数据来源。
compatibility: 格物工作台受管会话；复用 ontoplato-gewu-modeling 的 import-*、connection-test、datasource 等命令；不写正式本体。
---

# 格物数据快速导入

## 目标

用户文件格式不可预期。不要要求平台为每种格式写解析器，也不要只会说“不支持”。**Agent 自己写一次性代码读原件、解析、清洗，输出标准表格，再通过同一个 `import-file` 入口写入系统。** 平台只负责确定性建表、写结构和物化行。

此预设加载 `ontoplato-gewu-modeling`，只使用其随包 `scripts/modeling.mjs` 的 `import-*`、`connection-test`、`datasource`、`overview`、`table`、`profile` 命令；不要调用 `write` 写本体。

## 文件导入：Agent 代码解析 → 标准 XLSX → import-file

1. 从本轮可读文件上下文获取用户附件的**实际本地路径**。不要猜宿主机路径，也不要读取工作区外文件。先确认用户要导入为数据来源，而不是只归档或建模。
2. 先检查原件的实际结构。若原件已是单行表头的简单 Excel，可先 `import-layout` 或直接导入；其余格式（如 JSON、JSONL、Parquet、XML、HTML、CSV、TSV、SQL dump、多 Sheet/多表头/多块表格等）由 Agent **在当前工作区写并运行代码**解析，不要手工逐行抄。
3. 把解析结果统一写成工作区中的标准 `.xlsx`：
   - 一张业务表一个 Sheet；多张表放同一本工作簿可归入同一数据来源；表名/Sheet 名有业务含义且稳定。
   - 每个 Sheet 第一行是干净、唯一、非空的字段名；第二行起是业务数据；不要合并单元格、公式或多行表头。
   - 只转成真实数据：保留原件不改；记录字段映射、行数、被过滤/转换的记录数和原因。不得编造、截断或静默丢数据。
   - 单文件保持在工具 20MB 上限内；大表按行完整拆分并说明分片，不允许截断。
   - 解析脚本/中间产物写在工作区，不调用外部账号或泄露源文件里的敏感内容。
4. 重新读取生成的 `.xlsx` 自检：Sheet 名、表头唯一性、实际行数/列数、关键单元格。必要时用 `import-layout` 取布局建议；标准表可直接声明：
   ```json
   {"path":"<工作区 normalized.xlsx 路径>","template_layout":{"rows":[{"row":1,"role":"field_name"}],"data_start_row":2}}
   ```
5. 调用 `import-file`（写操作由标准输入提供 JSON；CLI 自己读取文件，限制 20MB）。平台原生确认后上传、创建文件型数据来源并调用原生接入流水线。`pending_confirmation` 时必须等待用户确认；成功后回执含 `datasourceId`、`datasourceName`、`sourceType`、`onboardingStatus`。若 `onboardingStatus` 不是 `completed`，只说明正在接入/待刷新；再以 `overview` 核对来源，以 `table`/`profile` 核对结构与字段。
6. 导入完成后，只有用户明确要求才继续建模/映射/质量评估/知识提取。解析依赖缺失、原件不可读、布局有歧义或回执失败时，报告**具体错误和已确认的部分**，不得用“上传成功”替代“接入完成”。

## 数据库快速接入

用户提供连接信息并要求新增数据来源时：先用 `connection-test` 只读验证数据库连接，再用 `datasource` 从标准输入提交（只接收 `name`、`type`、`description`、`tags`、`config`）。密码、连接串等只在标准输入/平台凭据中，不在回复中复述；`pending_confirmation` 时等待平台确认，`applied` 后再用 `overview` 回读来源名称和 ID。不要把数据库整库数据拉到平台，只登记来源与结构。

## API 数据源接入

- `api-drafts` / `api-draft '{"draft_id":"..."}'`：读取当前项目的 API 接入草稿。
- `api-source-apply` 从标准输入接收 `op`：`create`（label 与候选 spec）、`update`（draft_id + 更新字段）、`probe`（draft_id + resource_id/resource_ids/select_all）、`commit`（draft_id + datasource_name 等）。写操作在原生确认后执行并返回回执；`commit` 由平台方法带 confirmed 标记提交，用户未明确确认不要调用。需要认证的凭据卡仍走现有平台凭据入口，不在对话或 CLI 回执里输出密钥。

## 边界

- 文档型文件（PDF/Word/PPT/Markdown 等）默认不登记成数据来源；只有用户明确要求抽取其中表格并接入时，才写代码抽取成标准表后导入；只归档/提取知识走 `ontoplato-gewu-extraction` 或平台资料库入口。
- 不把未解析的原件、未验证的中间 Sheet 或未成功的 import 回执说成已导入；不声称支持某个格式靠猜，以实际脚本和回执为准。
- 原始文件、解析错误、准入排除项和真实行数/回执以本轮工具返回为准；只报告实际成功的数据来源、表和行。
