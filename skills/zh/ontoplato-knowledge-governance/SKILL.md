---
name: ontoplato-knowledge-governance
description: 系统性整理和审查本域业务知识与业务模型说明：用户说“把这份制度/文档里的口径整理进来”“从历史对话里总结业务规则”“检查现有知识有没有冲突或过时”“出一份知识治理报告”时使用。可从资料或历史对话中抽取带出处的知识并导入待审，维护治理进度与治理报告。对话中单条口径直接保存用 ontoplato-knowledge-submit；要改业务模型本身用 ontoplato-model-builder。
compatibility: 需要 Node.js 24+、OntoPlato 本体服务地址及具备治理权限的凭据。
---

# 知识治理

本技能用于系统性地审查已有业务模型（本体）与业务知识、从非结构化资料或历史运行中抽取带溯源的知识、按权限边界导入待审条目，并在服务端持续维护可恢复的治理工作记录。

从工作区根目录执行 `node <this-skill>/scripts/governance.mjs <command> <json|@file>`，其中 `<this-skill>` 指本 `SKILL.md` 所在目录，`@file` 参数路径相对于工作区根目录。全部命令参数与回执见[命令参考](references/commands.md)，非结构化抽取与导入步骤见[知识抽取流程](references/extraction.md)。

## 区分阶段与按任务选路

先分清用户当前要做到哪一步，只做到要求的这一步，不越权也不加多余确认：

- **本次回答或仅审查/提建议**：确认术语含义、核对冲突、起草建议或更新治理工作记录，均**不会**写入业务知识。
- **明确要求保存/导入新建业务知识**：
  - 常规平台问答中用户当场确定并要求保存的单条业务口径，统一改用 `ontoplato-knowledge-submit`，本技能不重复其提交流程。
  - 治理任务中明确要求保存新条目时，按[知识抽取流程](references/extraction.md)登记来源后，平台内外均可用 `import-pending` 提交待审。无需另开表单或重复询问。
  - 仅当用户明确要求先在实时页面表单中查看/修改后再保存，或对应表单已有未保存编辑时，才走实时页面表单。
- **待审（`status = 0`）**：`import-pending` 与平台外 `import-knowledge` **只能新增待审条目（`status = 0`），不能更新、批准或删除已有业务知识**。按服务端回执如实区分新导入的待审条目（`imported`）与已存在未变动的条目（`skipped`，回执不表明其审批状态），绝不把待审导入说成“已生效”。
- **管理员批准生效与已有条目变更**：待审条目仅在管理员审核通过后才会用于后续问答。涉及修订已有条目，或用户明确要求审核/删除已有条目且具备相应权限时：
  - 具备实时页面工具（`present`、`fill_form`、`page_action`）时，通过 `/ontology/knowledge` 实时表单或该页已声明的操作（见 `ontoplato-page-operator`）办理；修订表单**只填变动字段并省略 `status`**以保留原审批状态，用户明确要求保存/审核/删除时直接发起对应 `page_action`，由平台按当前确认模式与权限处理，不绕过正式审批。
  - 无页面工具时没有直接更新、审批或删除命令，必须以带 `sourceIds` 的结构化提案返回并明确说明哪些变更尚未落库。

## 连接与治理写入窗口

脚本按运行环境自动适配连接并管理治理写入窗口：

- **平台内托管运行**：宿主注入 `ONTOMATO_SKILL_SCENARIO=platform`、`ONTOMATO_GOVERNANCE_WINDOW_URL` 与 `ONTOMATO_EXECUTION_CALLBACK`。每条涉及治理记录的命令自动经回调解析当前有效写入窗口，工作区在 `work/.governance-platform-window.json` 中跨轮仅保留记录 `id`，运行结束或停止时由宿主自动关闭写入窗口。**平台内运行切勿调用 `close` 或切换到外部 `begin`。**
- **平台外独立运行**：配置 `ONTOMATO_ONTOLOGY_URL`（或 `ONTOMATO_URL`，自动推导 `/api/data-query`）及 `ONTOMATO_GOVERNANCE_TK` / `ONTOMATO_API_KEY` / `ONTOMATO_TK`（缺省时回退读取当前目录或技能目录 `application.yml`，可选 `ONTOMATO_LANGUAGE`、`ONTOMATO_CORRELATION_ID`）。执行 `begin`（`{"message":"待治理资料"}`，可带已有 `id` 续接）开启外部窗口（若尚未开启，首条常规命令也会自动开启；外部 `begin` 会替换上一个窗口、不创建运行时智能体，并以调用人自身权限执行），在 `work/.governance-run.json` 中保留返回 ID，完成后调用 `close`。窗口过期或关闭后写操作会返回 HTTP 409，须显式开启新一轮。
- **目标域前置条件（向量模型与本地资料来源）**：
  - 执行 `import-pending` 或平台外 `import-knowledge` 写入待审业务知识前，**目标域必须已配置可用的 Embedding（向量）模型**（在系统设置 → 模型设置中配置 `baseUrl` / `modelName` / `dimensions`）；新建空域若未配置向量模型，导入接口会返回 HTTP `422 MODEL_NOT_CONFIGURED` 且不做任何写入。
  - `read-input` 登记的是当前 `begin.message` 中的文本来源，不直接上传本地磁盘文件；在平台外治理本地短文档时可将原文放入 `begin.message`，若文档较长应按章节拆分多轮 `begin`（携带同一工作记录 `id`）或提炼关键摘录与章节出处登记来源。

## 审查与治理工作记录

- 始终保留宿主返回的来源 ID、原始证据与不确定性，严禁编造业务规则、指标、对象类或关系。
- 持续通过 `read-work-record` 与 `update-work-record` 将治理进展、已审条目与问题清单保存到服务端工作记录，确保跨轮或上下文压缩后可无缝恢复并对问题去重（同一分歧始终更新同一问题 ID）。
- 仅确认术语或口径含义本身不会自动保存任何知识资产。

## 治理报告与站内链接

撰写面向人的治理报告时遵循 `ontoplato-report` 技能规范，将常规分析报告写入 `outputs/reports/<name>/report.md` 并在最终回复中链接，正文须包含：

- 撰稿时刻的摘要与审查进度（已知总数时注明 `已审查 N / 总计 M`）；
- 每条发现的分类（`ontology`/`knowledge`/`data`）、状态（`proposed`/`pending`/`confirmed`）、问题描述、当前表述/状态、修改建议与依据；
- 以简短摘录引用来源：业务知识条目链接至 `#/ontology/knowledge`，历史运行链接至对应对话（`#/agents/chat?sessionId=<sessionId>`）。

治理报告是撰稿时刻的快照；后续轮次有新进展时写出新版报告。回复中的 `outputs/reports/<name>/report.md` 与 `#/...` 页面链接必须保持站内相对路径（链接文案可适配读者语言），**切勿拼接 `ONTOMATO_*_URL` 宿主域名，也不要对页面链接使用图片语法**。

## 人工拍板提问协议（`needsInput`）

仅当存在依据现有资料无法决定的业务分歧（例如采纳哪条修订建议、冲突定义如何定夺）需要人工拍板时，通过原生 `agent` 工具发起待确认提问；不要用它询问技术参数，也不要对用户已明确要求的导入再问一次是否保存：

- `op: "send"`、`session: "parent"`、`needsInput: true`；
- 提供带说明的 `options` 列表，且**有且仅有一项**标注 `isDefault: true`，同时提供 `defaultAssumption`。

待拍板问题过多时按优先级分轮提出，不要一次堆砌过多问题；读者也可直接在对话中回复决定。

## 交付与办不成时

向用户交付结果时用业务语言说清实际导入的待审条目、跳过或未变更项以及尚未落库的建议，清楚区分待管理员审核与已批准生效；不复述状态码、来源 ID、窗口文件（如 `work/.governance-platform-window.json`）等内部细节，除非用户问起。审查发现业务模型本身需要修改时，把建议交给 `ontoplato-model-builder` 办理（有建模权限时）或请本域建模负责人处理。

- **权限不足（403）**：说清哪些已导入或已记录、哪一步被拒，按结构化 403 报出缺失的权限名称，并按 `ontoplato-permission`「看懂被拒并指路」区分找作者还是本域管理员，不猜测，不转贴原始 `detail`、HTML 或堆栈。
- **本域未配置向量模型**（导入返回 `MODEL_NOT_CONFIGURED`）：请本域管理员先在系统设置的模型设置中配置。写入窗口过期或已关闭（409）时按上文开启新一轮。这些都不是平台缺陷。
- 只有核实为平台确实缺少的治理能力，或可复现的服务端错误，才按 `ontoplato-feedback` 征询用户后反馈。
