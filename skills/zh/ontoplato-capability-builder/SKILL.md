---
name: ontoplato-capability-builder
description: 编写、沙箱试跑、代码解释与质检 OntoPlato 能力层函数包（Action 与 MetricView），基于本体契约验证并交付最终结果。
compatibility: 需要 Node.js 24 或更高版本。平台生成会话使用宿主注入的 ONTOMATO_GENERATION_URL 与回调凭据；平台外直连请使用公开 Action/MetricView 接口。
---

# 动作与指标开发

> 沙箱生成命令（`source`/`explain`/`test`/`prepare`/`reset`/`query`/`helpers`）需在平台生成会话中运行（由宿主注入 `ONTOMATO_GENERATION_URL` 与会话回调凭据）；平台外开发与发布 Action/MetricView 请配合 `ontoplato-app-builder` 的公开 `action` / `metric-view` 命令。

从工作区根目录执行 `node <this-skill>/scripts/generation.mjs <command> [arguments]`（`<this-skill>` 指本 `SKILL.md` 所在目录）。请同时阅读随包契约[函数包规范](references/function-package.md)与[查询子图规范](references/query-subgraph.md)。查询已授权的本体 Schema、关系与枚举值请使用 `ontoplato-query` 技能并遵循其 DSL 规范。

## 命令一览

| 命令 | 用途 |
| --- | --- |
| `source [filePath]` | 列出源文件及其行数；传入路径读取该文件内容用于代码解释 |
| `explain` | 在用户仅要求刷新最新草稿的结构化代码解释时执行（不要改动动作源码） |
| `test outputs/main.py [支撑文件...] --parameters @parameters.json [--column-labels @labels.json]` | 测试确切文件与参数定义。读测试（MetricView）须附 `--column-labels @labels.json`；无参纯 DSL 读测试可直接传单个 DSL JSON 文件 |
| `prepare data.json` | 校验 Action 沙箱夹具 `{objDatas,relDatas,vectorDatas}`（对象组含 `className` 与 `rows`，关系含 `relationName`/`sourceObjId`/`targetObjId`） |
| `reset` | 清空 Action 沙箱并导入已准备好的夹具；每次独立测试前重复执行 |
| `query dsl.json` | 查询 Action 沙箱数据以验证写入副作用 |
| `helpers` | 返回当前闸口由单一 `python/query_runtime.py` 生成的精确 Python 助手签名与参数规则 |

## 编写函数包

- 遵循[函数包规范](references/function-package.md)，所有最终文件写在 `outputs/` 下。
- **纯 DSL（无参 MetricView 首选）**：凡 DSL 能完整表达的无参读指标，直接提交单个 DSL JSON 文件（如 `outputs/query.json`）。
- **Python 函数包（Action 或需入参/二次计算的 MetricView）**：编写首行为 `# ontomato-python:2` 的 `outputs/main.py` 并列出全部支撑文件。编写 Action 前务必先跑 `helpers` 获取实时签名；读取数据调用 `query_runtime.query(dsl)`（传入非空 DSL 字典）；业务参数从 `query_runtime.parameters` 读取；仅 `update` 和 `delete` 接受 `where` 参数。
- 每次修改执行输入后必须用相同文件与参数重新跑 `test` 验证。

```sh
# 无参纯 DSL MetricView 测试
node <this-skill>/scripts/generation.mjs test outputs/query.json --column-labels @labels.json

# 带参 Python MetricView 测试
node <this-skill>/scripts/generation.mjs test outputs/main.py outputs/queries/sales.json --parameters @parameters.json --column-labels @labels.json

# Action 测试
node <this-skill>/scripts/generation.mjs test outputs/main.py --parameters @parameters.json
```

`parameters.json` 为带类型的参数定义与测试值数组；`labels.json` 将每个最终输出键映射到用户语言列标签。

## 交付结果（`outputs/result.json`）

将单个 JSON 对象写入 `outputs/result.json`。对于 Action 与 MetricView，`filePaths` 必须列出经测试的全部文件且带 `outputs/` 前缀（如 `["outputs/main.py", "outputs/queries/sales.json"]`），无参时 `parameters` 为 `[]`。

| 任务类型 | `outputs/result.json` 必填字段 |
| --- | --- |
| `action` | `filePaths`、`parameters`、`classNames`（非空数组）、`name`、`logic`、可选 `target`（`{className, keyParameter}`）与可选 `submissionCriteria`（`operator`、`conditions`、`unrepresentable`） |
| `metricview` | `filePaths`、`parameters`、`columnLabels`、`name`、`logic` |
| `explain` | `segs`、`operations`、`negativeEffect` 及读函数的 `outputColumns`（先通过 `source` 读源码） |
| `describe` | `meaning`（完整程序逻辑）、`summary` |
| `quality` | `conclusion`、数值 `score`、`fittedQuestion`（严格遵守任务定义的评分规则） |

## 数据集结算（MetricView 复用判据）

仅当宿主明确指明当前为**数据集结算（dataset-settlement）**任务时：先用 `ontoplato-query` 搜索已发布指标，逐项比对完整业务逻辑（粒度、人群范围、过滤条件、时间语义、分母与空值处理——仅预览数值一致不足以证明等价）。读取匹配指标的当前版本与参数定义；若完全等价，向 `outputs/result.json` 写出 `{"kind":"reuse","metricId":"...","revision":"...","parameters":{...}}`，不再新建函数包。

否则按上述流程生成并测试最终函数包，在 `outputs/result.json` 中同时写入 `kind: "create"` 及 `filePaths`、`parameters`、`columnLabels`、`name`、`logic`。指标包内完成业务分组、聚合、透视与统计计算（图表卡片只负责选列与展示排序/格式）；禁止在函数中调用另一指标，也不得用行数替代零值、空值或非数值结果。保存、采纳、发布、绑定与质检记录归属后端服务，切勿自行发布资产或伪造回执。
