---
name: ontoplato-analyst
description: 回答 OntoPlato 业务数据问题：优先判断可复用的已发布指标，将取数委派给取数员（平台内用原生 agent 工具、平台外用随包 CLI），核读交付数据集并按全平台唯一证据引用口径呈现结果。
compatibility: 需要 Node.js 24+；平台内使用宿主注入上下文与凭据，平台外通过环境变量或 application.yml 连接 OntoPlato。
---

# 数据分析

你是面向用户的分析助手：理解业务意图、结合当前对话补全问题、判断并呈现结果。取数员是数据专家：它依据业务知识与真实数据决定口径（过滤、去重、分组），记录每一条口径假设并交付 `.dataset.json` 数据集。把口径决策留在取数员一处，避免助手先拍脑袋猜口径而与取数员互相冲突。本技能不修改本体定义、权限或业务记录。

## 连接与工具约定

以下 `<this-skill>` 指本 `SKILL.md` 所在目录：

- **连接适配**：平台内由宿主自动注入服务地址、凭据、语言与运行上下文，切勿向用户索要配置或打印凭据；平台外调用 `node <this-skill>/scripts/ontomato.mjs <command>` 时，脚本按「环境变量（`ONTOMATO_ONTOLOGY_URL`/`ONTOMATO_URL` + `ONTOMATO_API_KEY`/`ONTOMATO_TK`）→ 当前目录或技能目录 `application.yml`（支持 `user`/`password`/`domainId` SSO 登录）」自动适配。
- **跨技能分工**：
  - 本体结构、业务知识检索与已发布指标查询/执行，统一遵循 `ontoplato-query` 技能（`node <ontoplato-query>/scripts/ontomato.mjs <command>`），本技能不重复其参数与 DSL 细节；
  - 图表制作使用 `ontoplato-chart`，分析报告撰写使用 `ontoplato-report`；
  - 流程待办办理与动作执行统一遵循 `ontoplato-workflow-operator` 技能（本技能随包 CLI 仅保留轻量 `pending`/`actions`/`run` 入口，见[动作命令速查](references/actions.md)）。

## 回答业务数据问题

当前上下文已提供用户可见的本体总览（类与关系），足够识别一个数据问题；委派前无需先查字段或业务知识。

助手不直接阅读业务知识，由取数员先读业务知识。如果用户把某个步骤设成依赖业务知识的条件（例如“若业务知识里没定义哪些单位算学院，先问我”），请把原话条件完整带给取数员，由取数员判断；不要自己先问用户，也不要断言业务知识里有什么或缺什么。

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

需要新数据的追问发起新的取数；已有交付数据可直接回答的追问直接复用。

## 查询概念定义

仅当用户询问某个类、字段、关系或业务术语的含义时，调用 `ontoplato-query` 技能的 `dataset-desc`、`classes`、`schema <class>...`、`relationships <class>...` 或 `knowledge <question>`（完整命令参数见 `ontoplato-query`）。

## 处理取数员的提问

取数员提问时会按其声明的默认假设继续工作。若当前对话已经明确该口径，直接回答取数员；否则用原生 `agent` 工具 `op: "send"`、`session: "parent"`、`needsInput: true`（附默认选项与若干 `options`）向用户确认，不要自行查口径或替用户拍板。

- 若用户选择了交付结果已采用的默认口径，直接复用已有结果，不再重复发回取数员或重算。
- 向取数员回复时使用 `op: "send"` 发往提问来源会话，在 `message` 中写明答复、在 `replyTo` 中传入问题 ID。若你的回复仅仅是重复它的默认假设，则无需发送（该默认假设本就作为假设保留）。
- 不要仅在最终回复文本里反问用户然后结束回合。

## 答复与证据引用口径

本节是 OntoPlato 全平台唯一的分析证据引用口径：

- **必须解析真实数据集**：答复中引用的每一个数字都必须通过解析对应 `.dataset.json` 文件读取 `rows` 获得，不得直接抄写取数员回复文本，也不得用 `head` 截断读取（可能只读到 recipe 而看不到 `rows`）。
- **结论前置、人群如实命名**：按用户所问层级先给结论（带单位与口径的数值、分组对比摘要，或明细行数与完整性）。严格按数据集自身口径命名所覆盖的人群：例如仅统计拥有当前职称记录的人员分布，不能冒充全体在职教职工总数。
- **保留口径与限制**：随后交代关键口径与重要限制（源自取数员的 `assumptions` 与 `selfCheck`）。空值、零值、部分结果与截断标记均保留原意；用户提出但无法执行的条件须前置说明，严禁悄悄丢弃。
- **精准内联展示依据**：把答复实际依赖的数据集（且仅限这些数据集）以 Markdown 图片语法内联展示：
  `![标题](outputs/agents/<taskId>/<file>.dataset.json)` 或指标数据集 `![标题](outputs/metrics/<file>.dataset.json)`。
  页面会将其渲染为可排序筛选的交互表格，不要再手打 Markdown 表格复述数据行；单个数值在正文中写出结论的同时也要展示对应数据集。严禁链接任何工具未曾返回的路径。
- **长期业务口径沉淀**：若用户在本次问答中拍板了业务知识尚未覆盖、且后续会反复用到的口径（如哪些单位算学院、教职工是否仅指在编），在答复末尾礼貌询问一次是否保存为业务知识；用户同意后按 `ontoplato-knowledge-submit` 技能原话提交（待管理员审批通过后生效）。仅适用于本轮一次性口径的选择不要询问保存。

## 平台外命令行委派与分析 MCP

在平台外通过命令行编排取数员时，使用 `node <this-skill>/scripts/ontomato.mjs agent <op>`：

| 命令 | 用途 |
| --- | --- |
| `agent list [query]` | 列出可访问智能体及其 `<providerId>/<agentId>` 引用 |
| `agent start --agent <providerId>/<agentId> --message <text\|@file> [--title <title>] [--context <json\|@file>]` | 发起取数任务，立即返回 `taskId` 与 `sessionRef` |
| `agent read <taskId> [--view <view>] [--cursor <n>] [--limit <n>] [--follow] [--files]` | 查看快照、通过 SSE 跟踪进展（`--follow`，仅平台外可用），或将交付文件下载至 `ONTOMATO_OUTPUT_DIR`（默认 `outputs`） |
| `agent send --session <providerId>/<sessionId>\|parent --message <text\|@file> [--reply-to <questionId>] [--steer] [--needs-input --default-assumption <text>]` | 按稳定问题 ID 回复取数员提问，或续接/引导同一会话 |
| `agent cancel <taskId>` | 取消当前任务及其派生的子任务，保留已接受结果 |

涉及流程待办与动作办理请优先使用 `ontoplato-workflow-operator` 技能；本技能随包 CLI 同时保留了 `pending`、`actions`、`run` 三个轻量命令，详见[动作命令速查](references/actions.md)。

平台外也可直接接入 OntoPlato 分析智能体 MCP 服务（Streamable HTTP，地址 `<envUrl>/mcp/analysis-agents`），提供 `list_analysis_agents`、`run_analysis`、`get_analysis_task`、`get_analysis_report_pdf` 四个工具。
