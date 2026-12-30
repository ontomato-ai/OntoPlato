---
name: ontoplato-capability-builder
description: "把业务口径做成可复用的统计指标，或把新增、修改、提交、审批回写等业务操作做成可执行的动作：查找已有指标和动作，编写、试跑、保存、发布并核对；也承接宿主指派的生成、代码解释、质检与数据集复用判定任务。只查现成指标用 ontoplato-query，办理已有动作或待办用 ontoplato-workflow-operator，多步审批流程用 ontoplato-workflow-admin。"
compatibility: Node.js 24+
---

# 动作与指标开发

先区分要回答的问题、要改变的业务状态和要完成的阶段。按业务粒度、对象范围、时间和计算口径找可复用指标。已有指标能回答就用 `ontoplato-query`。要写入业务数据时才设计动作，明确操作对象、办理条件、预期变更和不应受影响的记录。多步审批用 `ontoplato-workflow-admin`。Interface 不定义读/写方法：MetricView 直接在 Function/DSL 中查询 Interface；Action 通过 Interface `actionDefs` 与实现类 `actions` 映射关联。

## 两条使用路径，不要混用

`<this-skill>` 表示本技能目录。使用当前任务的工具和回执判断能做什么。沙箱中存在回调地址不能证明本轮已获授权。平台内可以用 Node.js 直接处理命令输出的 JSON，需要临时文件时用 `$TMPDIR`。

- **日常维护：`capability.mjs`**。应用构建、工作台对话中的普通配置和平台外开发都用 `node <this-skill>/scripts/capability.mjs <命令>`，函数包写在定义的 `function.files` 中，路径不带 `outputs/` 前缀。
  - 查找：已知发布名称直接用 `action get --name "动作名"` 或 `metric-view get --name "指标名"`，不用猜所属类。已知 ID 或遇到重名时用 `get <id>`。只知道业务对象时才用 `find <类名> [问题]` 查找候选。
  - 动作按 `save -> trial -> publish` 推进，见[动作命令和完整样例](references/actions.md)。写之前用 `action context` 查实际助手签名。已发布动作的代码冻结，改代码要省略 ID 另存为新草稿，试跑通过后再发布。
  - 用户在智能体对话附带文件并要求执行文件型 Action 时，先核对 Action 参数和文件权限；运行时会显示确切附件路径（如 `inputs/guide.md`）。从 `work/` 目录调用时，对应路径为 `../inputs/guide.md`；调用 `action execute <id> '<参数 JSON>' --file ../inputs/guide.md`。多个文件按 Action 的 `TYPE_FILE` 参数声明顺序绑定；不得转发会话外文件或猜测路径。
  - 指标按 `generate [--save] -> publish -> execute` 推进，见[指标命令和完整样例](references/metrics.md)。`generate` 先在实时数据上试跑，加 `--save` 才保存草稿；修改已发布指标时保留原 ID，保存后须重新发布。
  - 只要求修改草稿就不发布。
- **宿主指派的生成会话：`generation.mjs`**。仅当宿主明确把生成、解释、质检或数据集结算交给本轮时，按下方[专用生成会话](#专用生成会话)使用沙箱命令，源文件放在 `outputs/`，结果写入 `outputs/result.json` 由宿主处理。生成会话内不用 `capability.mjs` 保存或发布；编写期自测也不能代替已保存动作的正式试跑。
- **办理实际业务**。按 `ontoplato-workflow-operator` 识别独立动作与当前待办。不要为验证定义直接执行业务动作。
- **查询本体与 DSL**：探索已授权的本体 Schema、关系、枚举值或执行只读 DSL，使用 `ontoplato-query` 并遵循其 DSL 规范。
- **随包契约**：编写任何函数包前，必须阅读随包参考文档[函数包规范](references/function-package.md)与[查询子图规范](references/query-subgraph.md)（两份文件由 `@ontomato/contracts` 单源镜像，保持英文原文契约以避免技术语义漂移）。Java 服务端路径不是工作区路径。

### 权限与限制

- `action context`、`metric-view context` 和 `metric-view generate`（含加 `--save` 时的试跑）只按当前身份读取数据并试跑。平台内对话中它们经应用构建通道执行，当前对话未挂载应用构建技能时返回 403“The App Builder skill is required”：这是当前对话入口的限制，不是账号缺权限，请用户到应用构建中办理。
- `save`、`publish`、`retire`、`delete` 等写入由服务端按当前身份裁决：需要对应的管理操作权限，修改他人已有定义还需该定义的编辑权。指标首次发布的使用范围见[指标命令](references/metrics.md)；动作的执行权另按 `ontoplato-permission` 授给使用它的角色。

## 何时可以交付

只查定义时，用 `get` 返回的字段回答。解释中的提示可能来自较早的模型版本，未核对当前结构时只把它当作提示。修改动作代码前区分草稿和已发布状态，按[动作命令](references/actions.md)选取试跑目标。正式发布前以服务返回的 `trialStatus`、`publishBlockedReason` 和 `effectiveWriteClasses` 判断试跑是否通过和允许写入哪些类。按 `ontoplato-permission` 另行核对使用授权。

## 对用户说明与卡点

向用户用业务语言说明：指标按什么口径统计哪些业务对象、按什么维度出结果；动作会对哪些业务记录做什么改动、满足什么条件才能办；现在是草稿、试跑已通过还是已发布，谁能用、在哪里用。不提 MetricView、Action、函数包、DSL、`callInterface`、`# ontomato-python:2`、`trialStatus`、类技术名或内部 ID，用户明确问技术细节时再给。

办不成时先交代已完成的步骤（如草稿已保存、试跑结果），再按报错中的 HTTP 状态、`code`、`message`、`params` 分流，不猜，也不转贴 `detail`、HTML 或堆栈：

- **试跑未通过或发布被挡**：是定义、样例或业务条件的问题，按 `publishBlockedReason` 或报错修正后重跑，不是平台不支持。
- **缺业务对象、字段或关联**：说明缺哪项；能建模的用户转 `ontoplato-model-builder`，否则请其联系本域数据建模负责人。
- **权限不足（403，上述应用构建通道限制除外）**：按结构化 403 报出缺失的权限名称，并按 `ontoplato-permission`「看懂被拒并指路」区分找对象作者还是本域管理员。
- **一次性故障或运行限制**：5xx、超时、凭据过期、参数错误或沙箱出网受限时，如实说明本次没成功及具体限制，不说成平台不支持。核对本技能说明与 `ontoplato-product-guide` 后确认当前版本确实不具备所需能力（例如跨动作共用事务），才用 `ontoplato-feedback` 按本轮情况草拟反馈，经用户确认后提交。

## 编写函数包

遵循[函数包规范](references/function-package.md)。文件包使用相对 POSIX 路径，最多 64 个文件、总计不超过 1 MiB UTF-8；保留根路径 `query_runtime.py`、`parameters.json`、`identity.json`、`query-status.json` 及 `_uploads/` 前缀不得占用。下文路径按生成会话的 `outputs/` 书写；日常维护写入 `function.files` 时去掉 `outputs/` 前缀：

- **纯 DSL（无参 MetricView 首选）**：凡单个 DSL JSON 对象（含非空 `answer.steps`）即可完整表达的无参读指标，直接提交单个 `.json` 文件（如 `outputs/query.json`）。平台自动识别纯 DSL 入口，直接派生代码解释与输出列血缘（`returnDef.sourceAnalysis`），无需启动 Python。
- **Python 函数包（Action，或需入参 / 多步合并 / 二次计算的 MetricView）**：
  - 入口文件为 `outputs/main.py`，**首行必须为 `# ontomato-python:2`**；支撑 `.py` 与 `.json` 模板文件置于同包目录，通过相对路径读取。
  - 写动作前查实际助手签名：日常维护用 `action context`，生成会话用 `generation.mjs helpers`。
  - 读取本体数据统一调用 `query_runtime.query(dsl)`（传入非空 DSL 字典）；多期走势一次取完整个时间范围的数据，在函数内分桶计算，不按周期循环逐期查询。业务入参从 `query_runtime.parameters` 读取；常用写助手签名为 `insert(className, [rowDict, ...])`（第二参须为对象字典列表）、`update(className, setValues, where)` 与 `delete(className, where)`（仅 `update` 和 `delete` 接受 `where`，且 `where` 必须是条件对象 `{"field":"...","operator":"=","value":...}` 或嵌套 `{"operator":"logic","and":[...]}` / `"or"`，禁止传列表或无条件全表操作）。
  - 写动作需要维护对象属性的知识文档时，用 `query_runtime.knowledge_bind_attribute(...)` 绑定已有文档、用 `query_runtime.knowledge_append_attribute(...)` 追加一个 Markdown 章节并发布新版本；具体签名、权限、幂等与试跑语义见[函数包规范](references/function-package.md)。知识库与本体写入没有共用事务。
  - 读函数向标准输出打印单张结果表 JSON：`{"answer": rows}`；结果列键名必须与 `columnLabels` 及输出血缘一致。每个输出列都写用户语言的列名，直接取自本体属性的列使用本体显示名；面板直接读取这里的列名，不再另配表头词条。
  - 仅 Action 写函数允许声明 `TYPE_FILE` 文件参数（读函数与 MetricView 禁止）；运行时文件暂存于 `_uploads/<paramName>/<sanitizedName>`。
- **Interface 查询与调用**：
  - MetricView 不绑定 Interface 方法。纯 DSL 或无参/带参 Python 函数直接把对象节点 `class` 写成 Interface 名；查询按同源实现类展开，需要区分具体对象时投影 `__ontomato_interface`、`__ontomato_class`、`__ontomato_key`。完整 DSL 规则见 `ontoplato-query`。
  - Action 通过 `query_runtime.callInterface(interface_key, action_key, class_name, object_key=None, arguments=None)` 分派 Interface 动作，只能在 Action 执行上下文中调用。签名、参数、权限、递归上限与无共用事务语义见[函数包规范](references/function-package.md#interface-action-dispatch)；具体映射与命令见[动作命令](references/actions.md#作为-interface-动作契约的具体实现)。
  - `callInterface` 会在宿主回调桥中保留本次交互登录令牌或后台 API Key，供内层 Action 的 Praxis 调用使用；不要从环境变量读取、打印或手工转发 `ONTOMATO_CALLER_TK` 或调用凭据请求头。
  - 准备被 Interface 实现类映射的 Action 时，首参必须为 `objectKey` 且类型为 `TYPE_STRING`（可接受 `None`）；该 Action 必须是写 Action、自动执行审批、不能声明 `TYPE_FILE` 参数，其余参数名称、类型和顺序必须与 Interface `actionDefs` 完全一致。映射关系保存在 ontomap 的 `interfaceImplementations[].actions`，不写在 Action JSON 内。

## 专用生成会话

仅在当前任务由宿主指定使用生成沙箱时，才执行以下命令。

### 沙箱生成命令一览

在工作区根目录执行 `node <this-skill>/scripts/generation.mjs <command> [arguments]`：

| 命令 | 参数与用途 |
| --- | --- |
| `source [filePath]` | 不带参数时列出当前草稿源文件清单；传入 `filePath` 时读取该文件完整源码（用于 `explain` 等场景）。 |
| `helpers` | 返回当前闸口由单一 `python/query_runtime.py` 生成的精确 Python 助手签名与参数规则；编写 Action 前必须先运行。 |
| `prepare <data.json>` | 校验并暂存 Action 沙箱夹具 `{objDatas, relDatas, vectorDatas}`（`objDatas` 每组含 `className` 与 `rows`；`relDatas` 含 `relationName`/`sourceObjId`/`targetObjId`）。仅准备夹具，不自动导入沙箱。 |
| `reset` | 清空 Action 沙箱并导入刚由 `prepare` 暂存的夹具；每次独立试跑前必须重新执行。 |
| `query <dsl.json>` | 在 Action 沙箱内执行 DSL 查询，验证写入副作用是否符合预期。 |
| `test <files...> [--parameters @parameters.json] [--column-labels @labels.json]` | 按确切文件内容与参数定义在沙箱内执行业务测试。MetricView 读测试须附 `--column-labels @labels.json`；无参纯 DSL 读测试可直接传入单个 DSL JSON 文件。 |

- **修改即重测**：每次修改任一源文件、参数定义或列标签后，必须用完全相同的最终文件集合和参数重新执行 `test` 验证。

```bash
# 无参纯 DSL MetricView 沙箱测试
node <this-skill>/scripts/generation.mjs test outputs/query.json --column-labels @labels.json

# 带参 Python MetricView 沙箱测试
node <this-skill>/scripts/generation.mjs test outputs/main.py outputs/queries/sales.json --parameters @parameters.json --column-labels @labels.json

# Action 沙箱测试（先 prepare + reset，再 test + query 验证副作用）
node <this-skill>/scripts/generation.mjs prepare sample.json
node <this-skill>/scripts/generation.mjs reset
node <this-skill>/scripts/generation.mjs test outputs/main.py --parameters @parameters.json
node <this-skill>/scripts/generation.mjs query verify-dsl.json
```

`parameters.json` 为带类型的参数定义与测试值数组（如 `[{"name":"limit","type":"TYPE_NUMBER","value":10}]`）；`labels.json` 将每个最终输出键映射到面向读者的语言列标签。

## 代码解释（`explain`）与查询质检（`quality`）

- **代码解释（`explain`）**：先调用 `source` 列出全部源文件并逐个读取完整源码，再生成面向整个文件包的结构化解释（`segs` 标注每个代码段的文件与行号范围、`operations`、`negativeEffect`，读函数另含 `outputColumns`，当 Python 代码将多条查询按字段关联时可附带 `joins`）。
- **程序描述（`describe`）**：基于完整源码产出无提示词偏见的程序逻辑说明（`meaning`）与简短摘要（`summary`）。
- **查询质检（`quality`）**：对照用户原始表述、最终结果与执行证据，严格按任务定义里的评分规则输出 `conclusion`、数值 `score` 与 `fittedQuestion`。

## 交付结果（`outputs/result.json`）

平台生成会话结束前，将单个 JSON 对象写入 `outputs/result.json`。对于 Action 与 MetricView，`filePaths` 必须列出经 `test` 验证的全部文件并带 `outputs/` 前缀（例如 `["outputs/main.py", "outputs/queries/sales.json"]`），`parameters` 与测试所用定义完全一致（无参时为 `[]`）。

| 任务类型 | `outputs/result.json` 必填字段 |
| --- | --- |
| `action` | `filePaths`、`parameters`（数组）、`name`、`logic`，可选 `target`（`{className, keyParameter}`）与 `submissionCriteria`（`operator`、`conditions`、`unrepresentable`）（写入范围由代码解读自动提取，无需手填 `classNames`；`CALL_INTERFACE` 不把内层 Action 的写入类并入外层） |
| `metricview` | `filePaths`、`parameters`、`columnLabels`、`name`、`logic` |
| `explain` | `segs`、`operations`、`negativeEffect`，读函数的 `outputColumns`（有 Python 查询间关联时可选 `joins`） |
| `describe` | `meaning`（完整程序逻辑）、`summary` |
| `quality` | `conclusion`、数值 `score`、`fittedQuestion` |

## 数据集结算（MetricView 复用判据）

仅当宿主明确指明当前为**数据集结算（dataset-settlement）**任务时执行以下判据：

1. 先用 `ontoplato-query` 搜索已发布 MetricView，读取候选指标的完整定义、当前 `revision` 与参数定义。
2. 逐项比对完整业务逻辑：**粒度、人群/对象范围、过滤条件、时间语义、分子分母与空值处理**——仅预览数值碰巧相同不足以证明等价。
3. **完全等价则复用**：向 `outputs/result.json` 写出 `{"kind":"reuse","metricId":"...","revision":"...","parameters":{...}}`，不再新建函数包。
4. **不等价则新建**：按上文流程编写并测试最终函数包，在 `outputs/result.json` 中同时写入 `"kind": "create"` 及 `filePaths`、`parameters`、`columnLabels`、`name`、`logic`。

通用硬约束：

- 所有业务分组、聚合、透视与统计计算必须在 MetricView 函数包内完成（图表卡片只负责选列、排序与视觉格式）。
- 禁止在函数内调用另一指标；禁止用行数替代零值、空值或非数值结果。
- 不得在 MetricView 或读函数中调用 `callInterface`；跨 Action 没有共用事务，不能依赖调用失败自动回滚已提交写入。
- 资产的持久化保存、采纳、发布、绑定、质检记录与权限校验完全归属后端服务；生成会话内切勿自行发布资产或伪造回执。
