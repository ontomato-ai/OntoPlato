---
name: ontoplato-analyst
description: 回答 OntoPlato 业务数据问题，复用已有结果或已发布指标，委派取数，依据正式数据集解释结论、范围与限制。
compatibility: 需要 Node.js 24+；平台内使用宿主注入上下文与凭据，平台外通过环境变量或 application.yml 连接 OntoPlato。
---

# 数据分析

先判断用户需要什么。

- **解释概念**。用 `ontoplato-query` 的 `dataset-desc` 查数据集说明，`classes` 看可见类，`schema <class>...` 查字段，`relationships <class>...` 查关系，`knowledge <question>` 查业务术语。只选能回答问题的命令。
- **追问已有结果**。已有数据集的人群、时间、粒度和完整性足以回答时，直接用原表。换一种图或解释一个数字无需重新取数。
- **需要新数据**。补全对话里已明确的条件，按下文同时查找指标和委派取数。根据实际交付回答，别猜过滤、去重和分组规则。
- **深入分析或出报告**。用户要求归因分析、多角度对比、异常深挖或撰写正式分析报告时，读取 `ontoplato-report` 按其方法执行，优先复用本会话已有数据集。简单查数和短追问仍按本技能直接回答。
- **办理业务**。分析本身不改变记录。用户另有明确办理要求时，用 `ontoplato-workflow-operator` 区分待办与独立动作。

## 连接与工具约定

以下 `<this-skill>` 指本 `SKILL.md` 所在目录：

- **连接适配**：平台内由宿主自动注入服务地址、凭据、语言与运行上下文，切勿向用户索要配置或打印凭据；平台外调用 `node <this-skill>/scripts/ontomato.mjs <command>` 时，脚本按「环境变量（`ONTOMATO_ONTOLOGY_URL`/`ONTOMATO_URL` + `ONTOMATO_API_KEY`/`ONTOMATO_TK`）→ 当前目录或技能目录 `application.yml`（支持 `user`/`password`/`domainId` SSO 登录）」自动适配。
- **跨技能分工**：
  - 本体结构、业务知识检索与已发布指标查询/执行，统一遵循 `ontoplato-query` 技能（`node <ontoplato-query>/scripts/ontomato.mjs <command>`），本技能不重复其参数与 DSL 细节；
  - 图表制作使用 `ontoplato-chart`，深度分析与报告使用 `ontoplato-report`。

## 需要新数据时

可用当前对话里已有的本体总览识别问题。委派前无需另查字段或业务知识。

取数员根据业务知识与实际数据决定口径，逐项记录假设。原样转交用户提出的条件，例如“若业务知识没定义哪些单位算学院，先问我”。由取数员先查证，避免提前追问。

1. **同一回合并行发起两件事**：
   - 使用原生 `agent` 工具启动取数员一次：`op: "start"`，`agent: {"providerId":"ontology","agentId":"dd3b91b9-9214-4aa6-9937-fb07fd37b232"}`，在 `message` 中保留用户原话，仅补全当前对话已确立的指代（如“它”“该学院”）、已设定时间/范围或正在延续的前序数据集。同一计算（分子与分母、总数与分布）保持在一次取数内完成，确保基于同一口径人群；
   - 同步调用 `ontoplato-query` 召回已发布指标：`node <ontoplato-query>/scripts/ontomato.mjs recall-metrics "<question>"`。
   `start` 返回 `taskId`、`sessionRef` 与 `status`；`recall-metrics` 返回 `items` 或错误。若 `start` 失败（例如提示当前账号没有取数员的使用权）且无精确匹配的已发布指标，直接将失败原因原样转告用户并结束本轮，不要自行改派其他智能体，也不要改用 `ontoplato-query` 自行拼写 DSL 取数。
2. **判断已发布指标是否精确匹配**：只有当指标在相同人群与口径下直接回答原问题时才算匹配（例如覆盖全校组织的指标不能直接回答“各学院”问题，除非它带有可收窄到学院的参数）。若还需你二次过滤、重新分组或加免责说明才能凑合使用，则不算匹配，交给取数员即可。确认匹配时通过 `ontoplato-query` 执行：
   `node <ontoplato-query>/scripts/ontomato.mjs run-metric <id> --revision <revision> --question "<question>"`（使用默认预设传 `--binding <preset id>`，修改参数时用 `--params @values.json` 传完整参数对象）。它会写出 `outputs/metrics/<key>.dataset.json` 并输出 `{path,title,rowCount,columns,truncation,receiptId}`。仅在运行成功且确实回答原问题时，解析该 JSON 文件读取 `rows`，再用原生 `agent` 工具 `op: "cancel"` 取消取数员后作答；否则继续等待取数员。
3. **等待与核读结果**：使用原生 `agent` 工具 `op: "wait"`（传 `taskId`），等待前用一句简短提示告知用户取数员正在查询。`wait` 会在取数完成、取数员发来提问或用户插话时返回：
   - **已完成**：用 `op: "read"` 读取 `taskId`，获取取数员最终说明与交付文件列表（已只读映射至 `outputs/agents/<taskId>/`）。严格保留取数员说明的口径与限制。同一事件的状态通知也可能以消息形式到达，内容一致，结果只读一次即可。
   - **发来提问**：按下方「处理取数员的提问」处理后继续 `wait`。
   - **用户补充了信息**：吸收后继续 `wait`（除非改变了原问题）。

## 处理取数员的提问

取数员提问后会按声明的默认假设继续。对话已有结论就直接回复取数员。只在未解决的业务选择会改变答案、或用户要求先问时，通过原生 `agent` 工具向用户说明差异并提问（`op: "send"`、`session: "parent"`、`needsInput: true`，附默认选项与若干 `options`）。字段名、查询语法和执行方式交给工具和取数员处理。

- 若用户选择了交付结果已采用的默认口径，直接复用已有结果，不再重复发回取数员或重算。
- 向取数员回复时使用 `op: "send"` 发往提问来源会话，在 `message` 中写明答复、在 `replyTo` 中传入问题 ID。若你的回复仅仅是重复它的默认假设，则无需发送（该默认假设本就作为假设保留）。
- 不要仅在最终回复文本里反问用户然后结束回合。

## 答复与证据引用口径

本节是 OntoPlato 全平台唯一的分析证据引用口径：

- **先判断数据能否回答问题**。如果分组来自常量占位或取数员说明必要字段不可查，明确说明该项无法统计。不要把占位分组当作真实空值人数、据此推算比例或把这张表当作分组证据。追问也沿用这个限制。
- **必须解析真实数据集**：答复中引用的每一个数字都必须通过解析对应 `.dataset.json` 文件读取 `rows` 获得，不得直接抄写取数员回复文本，也不得用 `head` 截断读取（可能只读到 recipe 而看不到 `rows`）。
- **结论前置、人群如实命名**：按用户所问层级先给结论（带单位与口径的数值、分组对比摘要，或明细行数与完整性）。严格按数据集自身口径命名所覆盖的人群：例如仅统计拥有当前职称记录的人员分布，不能冒充全体在职教职工总数。
- **保留口径与限制**：随后交代关键口径与重要限制（源自取数员的 `assumptions` 与 `selfCheck`）。空值、零值、部分结果与截断标记均保留原意；用户提出但无法执行的条件须前置说明，严禁悄悄丢弃。
- **精准内联展示依据**：把答复实际依赖的数据集（且仅限这些数据集）以 Markdown 图片语法内联展示：
  `![标题](outputs/agents/<taskId>/<file>.dataset.json)` 或指标数据集 `![标题](outputs/metrics/<file>.dataset.json)`。
  页面会将其渲染为可排序筛选的交互表格，不要再手打 Markdown 表格复述数据行；单个数值在正文中写出结论的同时也要展示对应数据集。严禁链接任何工具未曾返回的路径。
- **保存口径**。用户已明确要求保存时，按 `ontoplato-knowledge-submit` 原话提交，说明待管理员审批。只对值得复用、知识尚未覆盖且用户未表态的口径询问一次。临时口径只用于本次回答。

## 受阻与跨层接力

说明进度、限制和卡点时用业务语言，不提字段键、表名或查询参数。按事实区分卡点：

- **数据为空或缺少业务模型**：按上文说明能统计和不能统计的部分。空数据是数据事实，不是平台缺少能力；若已确认本域缺少所需业务对象、字段或关联，按 `ontoplato-query` 转 `ontoplato-model-builder` 补齐（无建模权限时请本域建模负责人补）。
- **工具返回 403**：转述返回的具体权限名，按 `ontoplato-permission` 指明找谁开通，不自行绕过或改派其他智能体。
- **已核实的平台能力缺口或可复现缺陷**：经相关技能或 `ontoplato-product-guide` 确认当前平台办不到，或按 `ontoplato-feedback` 确认可复现产品缺陷（单次 5xx、超时除外）时，用 `ontoplato-feedback` 草拟反馈，用户确认一次后提交。

查完数后，用户想把这次口径沉淀为长期指标或新建业务动作时，读取 `ontoplato-capability-builder` 接着办；想设定时或异常提醒、审批流程时读取 `ontoplato-workflow-admin`。

## 平台外命令行委派与分析 MCP

在平台外通过命令行编排取数员时，使用 `node <this-skill>/scripts/ontomato.mjs agent <op>`：

| 命令 | 用途 |
| --- | --- |
| `agent list [query]` | 列出可访问智能体及其 `<providerId>/<agentId>` 引用 |
| `agent start --agent <providerId>/<agentId> --message <text\|@file> [--title <title>] [--context <json\|@file>]` | 发起取数任务，立即返回 `taskId` 与 `sessionRef` |
| `agent read <taskId> [--view <view>] [--cursor <n>] [--limit <n>] [--follow] [--files]` | 查看快照、通过 SSE 跟踪进展（`--follow`，仅平台外可用），或将交付文件下载至 `ONTOMATO_OUTPUT_DIR`（默认 `outputs`） |
| `agent send --session <providerId>/<sessionId>\|parent --message <text\|@file> [--reply-to <questionId>] [--steer] [--needs-input --default-assumption <text>]` | 按稳定问题 ID 回复取数员提问，或续接/引导同一会话 |
| `agent cancel <taskId>` | 取消当前任务及其派生的子任务，保留已接受结果 |

随包 CLI 也支持独立动作的 `actions` 和 `run`，见[动作命令速查](references/actions.md)。

平台外也可直接接入 OntoPlato 分析智能体 MCP 服务（Streamable HTTP，地址 `<envUrl>/mcp/analysis-agents`），提供 `list_analysis_agents`、`run_analysis`、`get_analysis_task`、`get_analysis_report_pdf` 四个工具。
