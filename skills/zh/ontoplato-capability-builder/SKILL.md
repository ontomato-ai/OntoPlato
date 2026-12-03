---
name: ontoplato-capability-builder
description: "OntoPlato 能力层函数包（Action 与 MetricView）唯一开发规范：编写 # ontomato-python:2 或纯 DSL 函数包、沙箱试跑、代码解释、查询质检、数据集结算复用判据，以及平台统一的 Action 三步闭环（save -> trial -> publish）。"
compatibility: Node.js 24+
---

# 动作与指标开发

本技能是 OntoPlato 能力层函数包（Action 与 MetricView）的唯一权威开发规范，涵盖函数包格式、平台生成会话内的沙箱试跑与交付、代码解释（`explain`）、查询质检（`quality`）、数据集结算复用判据，以及全平台统一的 Action 三步发布闭环（`save -> trial -> publish`）。

## 运行模式与连接方式

- **平台生成会话（沙箱开发模式）**：本技能随包脚本 `node <this-skill>/scripts/generation.mjs <command>`（`<this-skill>` 指本 `SKILL.md` 所在目录）依赖平台生成会话注入的 `ONTOMATO_GENERATION_URL` 与回调凭据 `ONTOMATO_EXECUTION_CALLBACK`，仅在活跃的平台生成会话内可用。
- **平台外或常规管理场景（含无生成会话的普通页面助手）**：若当前环境未注入 `ONTOMATO_GENERATION_URL`（非系统级生成会话），不要强行调用 `generation.mjs`；请按本技能规范在页面表单直接操作，或通过 `ontoplato-app-builder`（`action` / `metric-view` 命令）与 `ontoplato-workflow-admin`（`action-save` / `action-trial` / `action-reexplain` / `action-publish` / `action-retire` 命令）调用平台公开接口完成保存、沙箱试跑、刷新解释、发布与退休。
- **查询本体与 DSL**：探索已授权的本体 Schema、关系、枚举值或执行只读 DSL，使用 `ontoplato-query` 并遵循其 DSL 规范。
- **随包契约**：编写任何函数包前，必须阅读随包参考文档[函数包规范](references/function-package.md)与[查询子图规范](references/query-subgraph.md)（两份文件由 `@ontomato/contracts` 单源镜像，保持英文原文契约以避免技术语义漂移）。Java 服务端路径不是工作区路径。

## 沙箱生成命令一览

在工作区根目录执行 `node <this-skill>/scripts/generation.mjs <command> [arguments]`：

| 命令 | 参数与用途 |
| --- | --- |
| `source [filePath]` | 不带参数时列出当前草稿源文件清单；传入 `filePath` 时读取该文件完整源码（用于 `explain` 等场景）。 |
| `explain` | 调用 `explainDraft`，仅在用户明确要求刷新当前会话最新草稿的结构化代码解释时执行（不修改动作源码）。 |
| `helpers` | 返回当前闸口由单一 `python/query_runtime.py` 生成的精确 Python 助手签名与参数规则；编写 Action 前必须先运行。 |
| `prepare <data.json>` | 校验并暂存 Action 沙箱夹具 `{objDatas, relDatas, vectorDatas}`（`objDatas` 每组含 `className` 与 `rows`；`relDatas` 含 `relationName`/`sourceObjId`/`targetObjId`）。仅准备夹具，不自动导入沙箱。 |
| `reset` | 清空 Action 沙箱并导入刚由 `prepare` 暂存的夹具；每次独立试跑前必须重新执行。 |
| `query <dsl.json>` | 在 Action 沙箱内执行 DSL 查询，验证写入副作用是否符合预期。 |
| `test <files...> [--parameters @parameters.json] [--column-labels @labels.json]` | 按确切文件内容与参数定义在沙箱内执行业务测试。MetricView 读测试须附 `--column-labels @labels.json`；无参纯 DSL 读测试可直接传入单个 DSL JSON 文件。 |

## 编写函数包

遵循[函数包规范](references/function-package.md)，生成会话中的所有最终源文件放在 `outputs/` 目录下（使用相对 POSIX 路径，最多 64 个文件、总计不超过 1 MiB UTF-8；保留根路径 `query_runtime.py`、`parameters.json`、`identity.json`、`query-status.json` 及 `_uploads/` 前缀不得占用）：

- **纯 DSL（无参 MetricView 首选）**：凡单个 DSL JSON 对象（含非空 `answer.steps`）即可完整表达的无参读指标，直接提交单个 `.json` 文件（如 `outputs/query.json`）。平台自动识别纯 DSL 入口，直接派生代码解释与输出列血缘（`returnDef.sourceAnalysis`），无需启动 Python。
- **Python 函数包（Action，或需入参 / 多步合并 / 二次计算的 MetricView）**：
  - 入口文件为 `outputs/main.py`，**首行必须为 `# ontomato-python:2`**；支撑 `.py` 与 `.json` 模板文件置于同包目录，通过相对路径读取。
  - 编写 Action 前务必先跑 `helpers` 获取实时运行时签名；不要臆造助手名称或参数顺序。
  - 读取本体数据统一调用 `query_runtime.query(dsl)`（传入非空 DSL 字典）；业务入参从 `query_runtime.parameters` 读取；常用写助手签名为 `insert(className, [rowDict, ...])`（第二参须为对象字典列表）、`update(className, setValues, where)` 与 `delete(className, where)`（仅 `update` 和 `delete` 接受 `where`，且 `where` 必须是条件对象 `{"field":"...","operator":"=","value":...}` 或嵌套 `{"operator":"logic","and":[...]}` / `"or"`，禁止传列表或无条件全表操作）。
  - 读函数向标准输出打印单张结果表 JSON：`{"answer": rows}`；结果列键名必须与 `columnLabels` 及输出血缘一致。
  - 仅 Action 写函数允许声明 `TYPE_FILE` 文件参数（读函数与 MetricView 禁止）；运行时文件暂存于 `_uploads/<paramName>/<sanitizedName>`。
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

## Action 三步发布闭环（全平台唯一权威口径）

无论通过界面、`ontoplato-app-builder` 还是 `ontoplato-workflow-admin` 创建和发布 Action，必须严格按「**保存草稿 → 沙箱试跑 → 校验发布**」三步推进：

1. **保存草稿（`POST /action/save`）**：
   - 将动作保存为 `PENDING_REVIEW` 草稿；**新建严禁自编 `id`（以及 `function.id`）**，必须省略 `id` 由服务端生成并返回，仅修改已有草稿时才传 `id`。
   - **严禁通过 `/action/save` 直接把 `status` 设为 `PUBLISHED`**。
   - **不再手填「返回类」（`returnDef.classNames`）**：动作的写入范围唯一来源于代码解读产出的结构化写操作对象类（参数 `classNames` 也不再算入写入范围），并经域 `classDef` 校验（出现域内不存在的类会直接判解读不合格）。
   - `/action/save` 立即返回草稿，函数侧（`Function`）的代码解释在后台异步生成并实时投影到动作；同域内相同 `codeHash` 的已就绪解读会自动复用，不重复调用模型。
2. **沙箱试跑（`POST /action/trial`——唯一对外试跑入口）**：
   - 必须在**代码解读就绪后**对已保存的动作（支持 `PENDING_REVIEW`）调用 `POST /action/trial`，载荷为 `{ "id": "<actionId>", "sample": { "objDatas": [...], "relDatas": [], "vectorDatas": [] }, "parameters": { ... } }`（解读尚未就绪时拒 `ACTION_EXPLANATION_REQUIRED` 或 `ACTION_EXPLANATION_FAILED`）。
   - 服务端一次完成：开业务库短表沙箱 → 载入样例 → 校验 `submissionCriteria` 并执行（**读操作跟执行人自身权限走且不超出样例，写操作严格按当前解读列出的写入类卡控，与线上授权完全一致**）→ 按规范摘要落盘试跑回执 → 销毁沙箱（**绝不落入生产库**）。
   - `sample` 可省略（默认空样例，仅允许纯计算 Python，禁止任何数据读写）；凡涉及数据读写的写动作，须在 `sample.objDatas` 提供对应技术类名的样例行（timestamp 字段样例使用 `yyyy-MM-dd HH:mm:ss` 格式），并在 `parameters` 中提供匹配的实参。`target`（`{className, keyParameter}`）仅用于操作既有对象的动作（会触发执行前目标存在性与可读性校验）；创建新对象的动作应省略 `target`，但仍须在 `sample.objDatas` 提供目标类样例行以建立沙箱表结构。
   - 试跑未通过（`passed=false`）视为失败；若代码尝试写入解读未列出的对象类，试跑与线上均会直接拦截并报错「解读没有列出这次写入：<类名>」——不提供手工改写入范围的入口，须点击「重新解读」（`POST /action/re-explain`）刷新解读，若反复解读仍漏报动态类名则需在代码中把写入类写明。常见拒码：`ACTION_NOT_FOUND`、`ACTION_EXPLANATION_REQUIRED`、`ACTION_EXPLANATION_FAILED`、`ACTION_TRIAL_INVALID`、`ACTION_TRIAL_FORBIDDEN`、`ACTION_TRIAL_SANDBOX_UNAVAILABLE`。
   - **规范摘要与重跑口径**：试跑回执按 `(domainId, codeHash, target {className, keyParameter}, parameters [{name, type, classNames}], writeClasses)` 绑定（`codeHash` 为规范化排序后 `function.files` 的统一 SHA-256 哈希，`writeClasses` 为解读提取的写入类集合）。**修改包内任一文件、目标类/主键参数、参数声明结构或重解后写入类清单发生变化，都会使旧试跑失效**，必须重新调用 `POST /action/trial`；仅更换试跑实参值不失效。平台生成会话内的 `generation.mjs test` 仅是解读前的编写期自测，不替代 `POST /action/trial`。
3. **发布与退休（`POST /action/setStatus`）**：
   - 发布（`status: "PUBLISHED"`）依次校验两道强制闸门：
     1. **解释就绪闸门**：函数解读已生成、通过域 Schema 写范围校验且哈希与当前文件包一致（未就绪拒 `ACTION_EXPLANATION_REQUIRED` / `ACTION_EXPLANATION_FAILED`，可稍等或显式调用 `POST /action/re-explain` 传入 `{"ids":["<actionId>"],"missingOnly":true}`，或调用 `POST /function/reExplain` 补齐）；
     2. **试跑通过闸门**：当前规范摘要最近一次试跑为通过（从未试跑或改定义/改写入清单后未重跑拒 `ACTION_TRIAL_REQUIRED`；最近一次试跑失败拒 `ACTION_TRIAL_FAILED`）。
   - **发布确认并冻结写入范围**：发布确认页与动作详情页均明示「此动作只会写入：……」。发布成功后，写入范围清单与代码一并冻结，线上只按冻结清单执行；已发布动作后续若再次重新解读且新解读清单与冻结值不同，页面仅提示差异、**绝不改动已冻结的运行期写入范围**（如需采用新范围，须新建动作并重新试跑后发布）。
   - 查询动作详情会返回 `effectiveWriteClasses`、`frozenWriteClasses`、`explainedWriteClasses`、`writeScopeDrift`、`writeScopeDriftDetail`、`trialStatus`（`passed` | `failed` | `notRun`）、`trialStatusLabel`、`lastTrialAt`、`lastTrialError`、`publishBlockedCode`、`publishBlockedReason`、`explanationStatus` 与 `explanationError`，用于定位阻塞原因。
   - 不再使用的已发布动作通过 `POST /action/setStatus` 置为 `UNUSED`（退休，不删除历史记录）。

## 代码解释（`explain`）与查询质检（`quality`）

- **代码解释（`explain`）**：先调用 `source` 列出全部源文件并逐个读取完整源码，再生成面向整个文件包的结构化解释（`segs` 标注每个代码段的文件与行号范围、`operations`、`negativeEffect`，读函数另含 `outputColumns`，当 Python 代码将多条查询按字段关联时可附带 `joins`）。若用户仅要求刷新现有草稿解释，直接运行 `explain` 命令，切勿篡改源码。
- **程序描述（`describe`）**：基于完整源码产出无提示词偏见的程序逻辑说明（`meaning`）与简短摘要（`summary`）。
- **查询质检（`quality`）**：对照用户原始表述、最终结果与执行证据，严格按任务定义里的评分规则输出 `conclusion`、数值 `score` 与 `fittedQuestion`。

## 交付结果（`outputs/result.json`）

平台生成会话结束前，将单个 JSON 对象写入 `outputs/result.json`。对于 Action 与 MetricView，`filePaths` 必须列出经 `test` 验证的全部文件并带 `outputs/` 前缀（例如 `["outputs/main.py", "outputs/queries/sales.json"]`），`parameters` 与测试所用定义完全一致（无参时为 `[]`）。

| 任务类型 | `outputs/result.json` 必填字段 |
| --- | --- |
| `action` | `filePaths`、`parameters`（数组）、`name`、`logic`，可选 `target`（`{className, keyParameter}`）与 `submissionCriteria`（`operator`、`conditions`、`unrepresentable`）（写入范围由代码解读自动提取，无需手填 `classNames`） |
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
- 资产的持久化保存、采纳、发布、绑定、质检记录与权限校验完全归属后端服务；生成会话内切勿自行发布资产或伪造回执。
