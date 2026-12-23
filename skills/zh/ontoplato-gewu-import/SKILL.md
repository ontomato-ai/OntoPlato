---
name: ontoplato-gewu-import
description: 在格物工作台把本轮可读的 Excel、CSV、TSV、SQL dump 等文件快速接入为数据来源，并在需要时建议/声明表头结构。
compatibility: 格物工作台受管会话；复用 ontoplato-gewu-modeling 的 import-*、connection-test、datasource 等命令；不写正式本体。
---

# 格物数据快速导入

## 目标

把用户本轮明确要接入的文件或数据库快速登记为项目数据来源，正确解析结构并回读；不把“上传/先放着”擅自升级成建模或知识提取。原生第一版文件快速导入支持 **Excel（.xlsx/.xls）、CSV、TSV、SQL dump（.sql）**；JSON/Parquet 与复杂的 AI 结构整理尚未原生开放时，要如实说明并给出可转换/走数据来源页的下一步，不能假装已导入。

此预设加载 `ontoplato-gewu-modeling`，只使用其随包 `scripts/modeling.mjs` 的 `import-*`、`connection-test`、`datasource`、`overview`、`table`、`profile` 命令；不要调用 `write` 写本体。

## 文件快速导入

1. 从本轮可读文件上下文获取本轮用户附件的**实际本地路径**。不要猜宿主机路径，也不要读取工作区外文件。先确认用户要导入为数据来源，而不是只归档或建模。
2. Excel 模板/多行表头可先读取表头建议：

```sh
node "<实际技能目录>/scripts/modeling.mjs" import-layout '{"path":"<本轮可读的 .xlsx/.xls 路径>"}'
```

该命令只读本地文件到内存并上传临时解析请求，不创建数据来源；返回 `suggested_layout`（每行 `role`、`data_start_row`）和预览行。`role` 支持 `field_name`/`display_name`/`type` 等；预览与建议只作为待确认依据，不猜测/覆盖用户声明。CSV/TSV/SQL 不需要布局。
3. 执行导入（写操作从标准输入提供 JSON；不需要把文件字节写进命令参数，CLI 自己读取路径并限制 20MB）：

```json
{"path":"<本轮可读文件路径>","template_layout":{"rows":[{"row":1,"role":"field_name"}],"data_start_row":2}}
```

`template_layout` 可省略（简单单行表头自动识别）。对应命令：`import-file`。它经平台原生确认后上传/创建文件型数据来源，并调用原生文件接入流水线解析结构和物化业务行；`pending_confirmation` 时必须等待用户确认，不得声称已导入。成功后回执含 `datasourceId`、`datasourceName`、`sourceType`、`onboardingStatus`。若 `onboardingStatus` 不是 `completed`，只说明正在接入/待刷新，不要声称表与行已经可用；之后用 `overview` 核对来源，用 `table`/`profile` 核对结构与字段。
4. 导入完成后，只有用户明确要求才继续建模/映射/质量评估/知识提取；不要自动启动这些阶段。SQL dump 的复杂不支持语法/缺主键提示若原生回执给不出，不能补造；需按实际错误报告。

## 数据库快速接入

用户提供连接信息并要求新增数据来源时：先用 `connection-test` 只读验证数据库连接，再用 `datasource` 从标准输入提交（只接收 `name`、`type`、`description`、`tags`、`config`）。密码、连接串等只在标准输入/平台凭据中，不在回复中复述；`pending_confirmation` 时等待平台确认，`applied` 后再用 `overview` 回读数据来源名称和 ID。不要把数据库整库数据拉到平台，只登记来源与结构。

## API 数据源接入
- `api-drafts` / `api-draft '{"draft_id":"..."}'`：读取当前项目的 API 接入草稿。
- `api-source-apply` 从标准输入接收 `op`：`create`（label 与候选 spec）、`update`（draft_id + 更新字段）、`probe`（draft_id + resource_id/resource_ids/select_all）、`commit`（draft_id + datasource_name 等）。写操作在原生确认后执行并返回回执；`commit` 由平台方法带 confirmed 标记提交，用户未明确确认不要调用。需要认证的凭据卡仍走现有平台凭据入口，不在对话或 CLI 回执里输出密钥。
## 边界

- 不把文档型文件（PDF/Word/Markdown 等）登记成数据来源；它们的归档/知识提取走 `ontoplato-gewu-extraction` 或平台资料库入口。
- 不把当前未支持的 JSON/Parquet/复杂多表头/多块工作表说成已支持；可建议用户先在原文件整理为受支持格式，或在数据来源页走现有导入入口。
- 原始文件、解析错误、准入排除项和真实行数/回执以本轮工具返回为准。只报告实际成功的数据来源/表/行，不能用“上传成功”替代“数据接入完成”。
