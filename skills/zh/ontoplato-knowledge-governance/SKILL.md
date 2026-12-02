---
name: ontoplato-knowledge-governance
description: 在 OntoPlato 中审查已有本体与业务知识、从非结构化资料抽取带溯源的知识、导入待审知识，并以可追溯证据维护治理工作记录与治理报告。
compatibility: 需要 Node.js 24+、OntoPlato 本体服务地址及具备治理权限的凭据。
---

# 知识治理

本技能用于系统性地审查已有本体与业务知识、从非结构化资料抽取带溯源的知识、按权限边界导入待审条目，并在服务端持续维护可恢复的治理工作记录。

从工作区根目录执行 `node <this-skill>/scripts/governance.mjs <command> <json|@file>`，其中 `<this-skill>` 指本 `SKILL.md` 所在目录，`@file` 参数路径相对于工作区根目录。全部命令参数详见[命令参考](references/commands.md)，非结构化抽取与导入步骤见[知识抽取流程](references/extraction.md)。

## 连接与治理写入窗口

脚本按运行环境自动适配连接并管理治理写入窗口：

- **平台内托管运行**：宿主注入 `ONTOMATO_SKILL_SCENARIO=platform`、`ONTOMATO_GOVERNANCE_WINDOW_URL` 与 `ONTOMATO_EXECUTION_CALLBACK`。每条涉及治理记录的命令自动经回调解析当前有效写入窗口，工作区在 `work/.governance-platform-window.json` 中跨轮仅保留记录 `id`，运行结束或停止时由宿主自动关闭写入窗口。**平台内运行切勿调用 `close` 或切换到外部 `begin`。**
- **平台外独立运行**：配置 `ONTOMATO_ONTOLOGY_URL`（或 `ONTOMATO_URL`，自动推导 `/api/data-query`）及 `ONTOMATO_GOVERNANCE_TK` / `ONTOMATO_API_KEY` / `ONTOMATO_TK`（缺省时回退读取当前目录或技能目录 `application.yml`，可选 `ONTOMATO_LANGUAGE`、`ONTOMATO_CORRELATION_ID`）。执行 `begin`（`{"message":"待治理资料"}`，可带已有 `id` 续接）开启外部窗口（若尚未开启，首条常规命令也会自动开启；外部 `begin` 会替换上一个窗口、不创建运行时智能体，并以调用人自身权限执行），在 `work/.governance-run.json` 中保留返回 ID，完成后调用 `close`。窗口过期或关闭后写操作会返回 HTTP 409，须显式开启新一轮。
- **目标域前置条件（向量模型与本地资料来源）**：
  - 执行 `import-knowledge` / `import-pending` 写入待审业务知识前，**目标域必须已配置可用的 Embedding（向量）模型**（在系统设置 → 模型设置中配置 `baseUrl` / `modelName` / `dimensions`）；新建空域若未配置向量模型，导入接口会返回 HTTP `422 MODEL_NOT_CONFIGURED` 且不做任何写入。
  - `read-input` 登记的是当前 `begin.message` 中的文本来源，不直接上传本地磁盘文件；在平台外治理本地短文档时可将原文放入 `begin.message`，若文档较长应按章节拆分多轮 `begin`（携带同一工作记录 `id`）或提炼关键摘录与章节出处登记来源。

## 审查与治理工作记录

- 始终保留宿主返回的来源 ID、原始证据与不确定性，严禁编造业务规则、指标、对象类或关系。
- 持续通过 `read-work-record` 与 `update-work-record` 将治理进展、已审条目与问题清单保存到服务端工作记录，确保跨轮或上下文压缩后可无缝恢复并对问题去重（同一分歧始终更新同一问题 ID）。
- 仅确认术语或口径含义本身不会自动保存任何知识资产。

## 知识抽取、待审导入与审批边界

当要求新增或修订业务知识时，严格遵循[知识抽取流程](references/extraction.md)并遵守以下权限与审批边界：

- **实时页面表单模式**（具备 `present`、`fill_form`、`page_action` 工具）：先执行 `import-knowledge` 生成实时表单字段。新建条目传 `status: 0`（待审）；修订已有条目时**只填发生变动的字段并省略 `status`**，以保留其现有审批状态。`form` 成员一次仅展示一张表单，逐条展示并等待用户审阅保存后再处理下一条；未保存条目须保持可见直到落定，且仅在用户明确要求时调用 `page_action` 请求保存。
- **无页面工具的后台/委派运行**：仅在明确要求导入新待审条目时，经当前治理窗口执行 `import-pending`。
- **平台外运行**：执行 `import-knowledge` 以调用人凭据经外部窗口导入待审条目；仅在所属方确认后报告导入结果。
- **权限与审批边界**：后台 `import-pending` 与平台外 `import-knowledge` **只能新增待审条目（`status = 0`），不能更新、批准或删除已有业务知识**。凡涉及修改、审批、删除或需保存前人工复核的建议，必须以结构化提案返回给用户或委派方，或通过实时页面表单交由有权限人员审阅保存。
- **单条对话口径提交**：在常规平台问答中由用户当场确认并同意保存的单条业务口径，统一改用 `ontoplato-knowledge-submit` 技能，本技能不重复其提交流程。

## 治理报告与站内链接

撰写面向人的治理报告时遵循 `ontoplato-report` 技能规范，将常规分析报告写入 `outputs/reports/<name>/report.md` 并在最终回复中链接，正文须包含：

- 撰稿时刻的摘要与审查进度（已知总数时注明 `已审查 N / 总计 M`）；
- 每条发现的分类（`ontology`/`knowledge`/`data`）、状态（`proposed`/`pending`/`confirmed`）、问题描述、当前表述/状态、修改建议与依据；
- 以简短摘录引用来源：业务知识条目链接至 `#/ontology/knowledge`，历史运行链接至对应对话（`#/agents/chat?sessionId=<sessionId>`）。

治理报告是撰稿时刻的快照；后续轮次有新进展时写出新版报告。回复中的 `outputs/reports/<name>/report.md` 与 `#/...` 页面链接必须保持站内相对路径（链接文案可适配读者语言），**切勿拼接 `ONTOMATO_*_URL` 宿主域名，也不要对页面链接使用图片语法**。

## 人工拍板提问协议（`needsInput`）

需要人工拍板（例如采纳哪条修订建议、如何定夺冲突定义）时，通过原生 `agent` 工具发起待确认提问：

- `op: "send"`、`session: "parent"`、`needsInput: true`；
- 提供带说明的 `options` 列表，且**有且仅有一项**标注 `isDefault: true`，同时提供 `defaultAssumption`。

待拍板问题过多时按优先级分轮提出，不要一次堆砌过多问题；读者也可直接在对话中回复决定。
