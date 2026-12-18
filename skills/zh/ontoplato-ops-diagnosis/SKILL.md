---
name: ontoplato-ops-diagnosis
description: 用户说“这个回答不对/数对不上”“刚才那次为什么失败”“页面或接口报错”“服务是不是出问题了”时，基于当前身份有权查看的只读证据（服务日志、运行记录与产物、配置、健康状态、数据结构说明、只读查询预览与运维知识）查清 OntoPlato 问答偏差或服务故障的根因并给出下一步。只诊断不修复；真正修改交给对应技能或运维人员。
compatibility: 需要 Node.js 24+ 与具备只读运维观测权限的凭据。
---

# 质量诊断

本技能只做**只读取证与故障归因**，不改动配置、数据、权限或运行状态。先看用户要查的是服务状态/配置、具体某次运行还是业务答复偏差：

| 用户目的 | 做法与完成依据 |
| --- | --- |
| 查服务健康、配置、元数据或运维知识 | 直接调用 `health`、`config`、`metadata` 或 `knowledge` 并给出简明结论，不额外追问业务口径。 |
| 排查具体问答运行、回合或自动测试用例 | 先用 `resolve` 解析 `assistant-run`、`turn` 或 `autotest-case`，再按需查 `session`、`run`、`artifact`、`logs` 与只读 `query` 定位最早偏差。一次“答复成功”不等于业务正确；仅当用户报告结果偏差且从运行证据与知识中无法判断期望口径时，再向用户问清期望结果。 |
| 排查服务报错或接口故障 | 直接查 `health`、`config` 与分服务 `logs`，结合运维知识归因，不先索要无关业务背景。 |
| 执行修复或变更配置 | 超出本技能范围。给出证据支撑的根因与下一步建议；真正修改模型、能力、权限或流程时，在用户明确要求后转交对应技能或运维人员处理。 |

## 只读取证 CLI

平台内运行与平台外直连共用同一命令 `node <this-skill>/scripts/ops.mjs <命令> '<JSON>'`（`<this-skill>` 为本技能目录，第二个参数为 JSON 对象字符串，默认 `{}`）。连接与鉴权由脚本自动解析：平台内自动使用宿主注入的 `diagnosis-evidence` 回调；平台外从 `ONTOMATO_URL` / `ONTOMATO_WORKBENCH_URL` 与 `ONTOMATO_API_KEY` / `ONTOMATO_TK`（或 `application.yml`）读取。凭据一律经环境变量或私密配置提供，绝不作为命令行参数传递。

| 命令 | 示例输入 | 用途 |
| --- | --- | --- |
| `resolve` | `{"kind":"assistant-run","sessionId":"...","runId":"..."}` | 解析目标标识；亦支持 `{"kind":"turn","turnKey":"..."}` 与 `{"kind":"autotest-case","testRunId":"...","caseId":"..."}`。 |
| `logs` | `{"service":"workbench","correlationId":"...","from":"2026-10-29T00:00:00.000Z","to":"2026-10-29T00:05:00.000Z","limit":20}` | 按服务查询日志。**`service` 必填**（`workbench`、`ontology` 或 `agent-runtime`，缺省报错 `Unknown service`）；默认 `limit` 为 20。 |
| `session` | `{"owner":"workbench","sessionId":"..."}` | 读取运行时会话信息（`owner` 为 `workbench` 或 `ontology`）。 |
| `run` | `{"owner":"workbench","sessionId":"...","runId":"..."}` | 读取单次运行时执行轨迹与工具调用事实。 |
| `artifact` | `{"owner":"ontology","sessionId":"...","artifactId":"...","content":true,"out":"work/source.ext"}` | 默认读产物元信息；`content:true` 读取不可变字节流，可选 `out:"work/..."` 保存到当前工作区相对路径（绝不读取宿主机路径）。 |
| `config` | `{}` | 读取当前服务与业务配置快照。 |
| `health` | `{}` | 读取各组件健康检查状态。 |
| `metadata` | `{"format":"json"}` | 读取本体元数据（支持 `json` 或 `markdown`，默认 `json`），供核对类名与字段名。 |
| `query` | `{"query":{"answer":{"steps":[...]}},"limit":1}` | 执行单个只读 DSL 预览查询以验证具体假设（外层 `limit` 为 1–25，默认 25）。 |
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
- 通过 DSL 内部的 `output.limit` 限制查询规模，通过外层 `limit`（1–25）限制返回预览行数。
- 仅用于以调用方当前数据权限验证具体假设；结果行仅为预览，必须保留 `receivedRowCount` 与 `upstreamTruncation`，绝不拿抽样结果推算全量总计。
- 本接口不暴露原始 SQL、Action、定时函数执行、Python 执行或任何环境写操作。

## 排查原则与证据边界

1. **逐服务独立取证**：分别排查 `workbench`、`ontology`、`agent-runtime`，翻页时将上页返回的 `nextCursor` 写入入参 `cursor` 并沿用完全一致的过滤条件与时间窗。
2. **严守标识与留存语义**：不要凭前缀猜测身份、覆盖目标的 `correlationId`，也不要把空日志推断为“未执行”。PostgreSQL 日志落盘为尽力而为且受保留期限制；运行时消息/产物与服务日志属于不同的拥有者与权限边界。
3. **按当前身份逐项取证**：每类证据由平台按当前用户身份和各证据属主分别判权，普通工作台成员也可能只拿到其中一部分。某项被拒（403）或无法访问时记为证据缺口，不切换身份、不转请高权限账号代查、不试探提权接口；受限证据（他人会话、服务日志、配置细节）不得转述给无权查看的成员。需要更深取证时，建议用户请本域管理员或运维人员接手。
4. **多源交叉比对**：综合比对用户可见结果、运行时工具与产物事实、相关服务错误以及当前受权数据，定位最早出现偏差的环节。

## 诊断结论与禁止事项

做故障或偏差诊断时，最终答复须清晰列出：

- **最早有证据支撑的偏差环节**；
- 引用的运行 ID、产物 ID、事件/关联 ID 及查询时间窗；
- 证据覆盖缺口（如保留期截断、权限不可达或输出缩略）；
- 建议的下一步操作（**建议修复不等于已执行修复**）。

面向业务用户时先用业务语言讲根因和影响（例如“这次回答按下单时间而不是发货时间统计，所以比报表少”），运行 ID、日志与技术细节只在用户要求或面向管理员、运维人员时给出。

下一步按根因点名去向：缺数据或业务模型有误转 `ontoplato-model-builder`；指标或动作口径有误转 `ontoplato-capability-builder`；助手配置问题转 `ontoplato-agent-builder`；权限不足按 `ontoplato-permission`「看懂被拒并指路」说明找对象作者还是本域管理员；不确定产品是否支持时查 `ontoplato-product-guide`。只有证据表明是可复现的平台缺陷，或核实确属平台缺少的能力，才按 `ontoplato-feedback` 征询用户后反馈；单次 5xx、超时、网关错误页、凭据过期或沙箱出网受限不算。

仅查询健康状态、配置或元数据时直接给出核对结果，无需强行套用长报告模板；需要留存长报告时，可使用常规工作区工具写入 `outputs/` 并在回复中以 Markdown 引用。**严禁**批量倾倒日志、从日志还原提示词、执行宿主机命令、扫描宿主机文件，或在未经用户明确在产品内操作的情况下启动测试/查询去复现故障。
