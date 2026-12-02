---
name: ontoplato-ops-diagnosis
description: 基于已授权的只读观测证据（服务日志、运行时会话与产物、配置、健康状态、元数据、只读 DSL 预览与运维知识）诊断 OntoPlato 问答或服务故障。
compatibility: 需要 Node.js 24+ 与具备只读运维观测权限的凭据。
---

# 运维诊断

先明确用户报告的现象与期望结果。在筛选日志之前，先解析传入的助手运行（`assistant-run`）、回合键（`turn`）或自动测试用例（`autotest-case`）。一次“答复成功”并不等于业务正确；缺少期望口径或期望结果时，先向用户问清。

## 连接方式与只读取证 CLI

平台内运行与平台外直连共用同一 CLI（`<this-skill>` 指本 `SKILL.md` 所在目录）：

- **平台内回调**：宿主已将 `ONTOMATO_WORKBENCH_URL` 指向 `/api/observe/evidence` 回调前缀，并注入 `ONTOMATO_EXECUTION_CALLBACK`（经 `X-Ontomato-Callback-Credential` 转发）及会话追踪头。
- **平台外直连**：将 `ONTOMATO_WORKBENCH_URL`（或 `ONTOMATO_URL`）设为 `/api` 之前的工作台基址，并设置 `ONTOMATO_API_KEY`（`X-API-Key` 头，优先）或 `ONTOMATO_TK`（`tk` 头），缺省时回退读取当前目录或技能目录 `application.yml`；可选设置 `ONTOMATO_RUN_ID`、`ONTOMATO_SESSION_ID`、`ONTOMATO_CORRELATION_ID`、`ONTOMATO_LANGUAGE`。凭据一律通过环境变量或私密配置提供，绝不作为命令行参数传递。

全部只读观测证据命令（第二个参数均为 JSON 对象字符串，默认为 `{}`）：

| 命令 | 示例输入 | 用途 |
| --- | --- | --- |
| `resolve` | `{"kind":"assistant-run","sessionId":"...","runId":"..."}` | 解析目标标识；亦支持 `{"kind":"turn","turnKey":"..."}` 与 `{"kind":"autotest-case","testRunId":"...","caseId":"..."}`。 |
| `logs` | `{"service":"workbench","correlationId":"...","from":"2026-10-29T00:00:00.000Z","to":"2026-10-29T00:05:00.000Z","limit":20}` | 按服务查询日志。**`service` 必填**（`workbench`、`ontology` 或 `agent-runtime`，缺省报错 `Unknown service`）；默认 `limit` 为 20。 |
| `session` | `{"owner":"workbench","sessionId":"..."}` | 读取运行时会话信息（`owner` 为 `workbench` 或 `ontology`）。 |
| `run` | `{"owner":"workbench","sessionId":"...","runId":"..."}` | 读取单次运行时执行轨迹与工具调用事实。 |
| `artifact` | `{"owner":"ontology","sessionId":"...","artifactId":"...","content":true,"out":"work/source.ext"}` | 默认读产物元信息；`content:true` 读取不可变字节流，可选 `out:"work/..."` 保存到当前工作区相对路径（绝不读取宿主机路径）。 |
| `config` | `{}` | 读取当前服务与业务配置快照。 |
| `health` | `{}` | 读取各组件健康检查状态。 |
| `metadata` | `{"format":"json"}` | 读取本体元数据，供核对类名与字段名。 |
| `query` | `{"query":{"answer":{"steps":[...]}},"limit":1}` | 执行单个只读 DSL 预览查询以验证具体假设。 |
| `knowledge` | `{}` 或 `{"path":"index.md"}` | `{}` 列出运维知识树；指定 `path` 读取具体运维知识文档。 |

```sh
node <this-skill>/scripts/ops.mjs resolve '{"kind":"assistant-run","sessionId":"SESSION_UUID","runId":"RUN_UUID"}'
node <this-skill>/scripts/ops.mjs logs '{"service":"workbench","correlationId":"CORRELATION","from":"2026-10-29T00:00:00.000Z","to":"2026-10-29T00:05:00.000Z","limit":20}'
node <this-skill>/scripts/ops.mjs session '{"owner":"workbench","sessionId":"SESSION_UUID"}'
node <this-skill>/scripts/ops.mjs run '{"owner":"workbench","sessionId":"SESSION_UUID","runId":"RUN_UUID"}'
node <this-skill>/scripts/ops.mjs artifact '{"owner":"ontology","sessionId":"SESSION_UUID","artifactId":"ARTIFACT_UUID","content":true}'
node <this-skill>/scripts/ops.mjs query '{"query":{"answer":{"steps":[{"graph":{"pattern_logic":"and","patterns":[{"objects":[{"idx":0,"variable":"item","class":"CLASS"}],"relationship":[]}]},"output":{"to_user":true,"fields":[{"variable":"item","field":"FIELD","as":"value"}],"limit":{"count":1,"offset":0}}}]}},"limit":1}'
node <this-skill>/scripts/ops.mjs config '{}'
node <this-skill>/scripts/ops.mjs health '{}'
node <this-skill>/scripts/ops.mjs metadata '{"format":"json"}'
node <this-skill>/scripts/ops.mjs knowledge '{"path":"index.md"}'
```

当单次响应超过 30,000 字符时（大型 `metadata`、`session` 或 `run` 响应常见），CLI 会显式输出 `abbreviated: true` 截断标记与前 30,000 字符预览；此时应通过 `resolve` 拿到具体 `artifactId` 后用 `artifact` 拉取单个产物，或缩小日志过滤范围/时间窗再取证，不得把截断预览当成完整证据。

### `logs` 合法过滤键与翻页参数

`logs` 接口采用严格参数校验，传入未声明字段（如 `q`、`search`、`path`、`kind`、`level`、`after` 或直接传 `nextCursor`）会直接报 `400 INVALID_LOG_QUERY`。仅允许以下字段：

- **必填**：`service`（`workbench` | `ontology` | `agent-runtime`）。
- **可选过滤键**：`correlationId`、`runId`、`sessionId`、`domainId`、`userId`、`instanceId`、`module`（例如 `http`）、`minLevel`、`from`、`to`（ISO-8601 时间戳）、`limit`（正整数，默认 20）。
- **翻页入参**：上页响应返回的游标字段名为 `nextCursor`，下一页请求时必须将其传入 **`cursor`** 键（而非 `nextCursor`），并保持其余过滤键与 `from`/`to` 时间窗完全一致。

## 只读 DSL 预览约束

- `query` 仅接受单个只读 DSL 对象（须含非空 `answer.steps`），类名与字段名取自 `metadata`，DSL 语法与两步临时表连接聚合规范遵循 `ontoplato-query` 技能。
- 通过 DSL 内部的 `output.limit` 限制查询规模，通过外层 `limit` 限制返回预览行数。
- 仅用于以调用方当前数据权限验证具体假设；结果行仅为预览，必须保留 `receivedRowCount` 与 `upstreamTruncation`，绝不拿抽样结果推算全量总计。
- 本接口不暴露原始 SQL、Action、定时函数执行、Python 执行或任何环境写操作。

## 排查原则与证据边界

1. **逐服务独立取证**：分别排查 `workbench`、`ontology`、`agent-runtime`，翻页时将上页返回的 `nextCursor` 写入入参 `cursor` 并沿用完全一致的过滤条件与时间窗。
2. **严守标识与留存语义**：不要凭前缀猜测身份、覆盖目标的 `correlationId`，也不要把空日志推断为“未执行”。PostgreSQL 日志落盘为尽力而为且受保留期限制；运行时消息/产物与服务日志属于不同的拥有者与权限边界。
3. **如实记录证据缺口**：无法访问某个本体源或某类证据时，将其记录为证据缺口；绝不切换身份或试探提权接口。
4. **多源交叉比对**：综合比对用户可见结果、运行时工具与产物事实、相关服务错误以及当前受权数据，定位最早出现偏差的环节。

## 诊断报告与禁止事项

最终报告须清晰列出：

- **最早有证据支撑的偏差环节**；
- 引用的运行 ID、产物 ID、事件/关联 ID 及查询时间窗；
- 证据覆盖缺口（如保留期截断、权限不可达或输出缩略）；
- 建议的下一步用户操作（**建议修复不等于已执行修复**）。

需要留存长报告时，可使用常规工作区工具将诊断报告写入 `outputs/` 并在回复中以 Markdown 引用。**严禁**批量倾倒日志、从日志还原提示词、执行宿主机命令、扫描宿主机文件，或在未经用户明确在产品内操作的情况下启动测试/查询去复现故障。
