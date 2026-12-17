# 命令参考

每条命令通过 `node <this-skill>/scripts/governance.mjs <command> [<json|@file>]` 执行，接受单个 JSON 对象（内联 JSON 或 `@file`）并输出 JSON。

| 命令 | 参数说明 |
| --- | --- |
| `begin` | 可选 `message`（默认 `"Govern knowledge through standard skills"`）与 `id`（续接已有治理记录）；平台外开启/续接外部治理窗口，平台内由宿主自动管理窗口，切勿切换至外部 `begin` |
| `close` | `{}`；关闭外部治理窗口（仅限平台外运行，平台内调用会报错） |
| `read-input` | `{}`；读取并登记当前用户的原始消息作为抽取来源 |
| `import-knowledge` | `items`：`{id, title, text, sourceIds, tags?}` 数组。平台内用于修订已有条目或用户要求先在表单审阅：查询现有业务知识并返回实时表单所需的 `items[].page`、`mode`、`form` 及更新用 `id`（不直接落库）；平台外按稳定 ID 经外部窗口直接导入新建待审记录 |
| `import-pending` | 参数同 `import-knowledge`。在平台内外均通过当前治理窗口写入新建待审记录。 |
| `read-knowledge` | `query?`、`id?`、`index?`、`offset?`、`maxChars?`（1000–20000）；首次从 `{}` 开始 |
| `read-ontology` | 分页参数同 `read-knowledge` |
| `search-history` | `query?`、`agentId?`、`from?`、`to?`、`offset?`、`limit?`（1–100）；首次从 `{}` 开始 |
| `read-history` | `hostId`、`runId`、`offset?`、`maxChars?`（1000–20000） |
| `read-evidence` | `hostId`、`runId`、`artifactId?`、`offset?`、`maxChars?`；读取运行时消息与产物 |
| `collect-turn-artifacts` | 参数同 `read-evidence`；仅读取已有运行时消息与产物，绝不采集日志 |
| `read-work-record` | 分页参数同 `read-knowledge` |
| `update-work-record` | 可选 `summary`、`notes`、`reviewedKnowledgeIds`、`issues` |

## 来源登记与问题记录字段

- 来源登记随对应读取命令自动完成，严禁用文件名或显示标签冒充宿主返回的来源 ID。
- `issues` 中每条问题保留 `id`、`title`、`category`（`ontology`/`knowledge`/`data`）、`status`（`proposed`/`pending`/`confirmed`）、`problem`、`before`、`after`、`basis` 与 `sourceIds`。
- 服务端会拒绝未声明的未知请求字段；报错后须按接口错误提示修正参数，切勿忽略失败。

## 历史检索说明

- `search-history` 返回历史记录列表与 `nextOffset`。时间边界使用 ISO 时间戳，`from` 包含、`to` 不包含；每条记录提供后续 `read-history`/`read-evidence` 所需的 `hostId` 与 `runId`。
- 仅返回用户问题、最终答复与产物，不返回反馈、决策或质量标注。
- `agentId` 为 `null` 表示早期运行未记录智能体标识。

## 待审导入回执与回调说明

在平台托管运行中，完成来源登记后可直接执行：

```sh
node <this-skill>/scripts/governance.mjs import-pending @work/arguments.json
```

脚本会通过 `$ONTOMATO_GOVERNANCE_WINDOW_URL` 解析当前有效窗口的记录 ID 与运行 ID，随后向 `$ONTOMATO_ONTOLOGY_URL/ontology/ai/knowledge-governance/<recordId>/runs/<runId>/actions/import_knowledge` 发起请求，两次请求均携带 `X-Ontomato-Callback-Credential: $ONTOMATO_EXECUTION_CALLBACK`，并由会话桥接补齐运行与会话头。

无论是 `import-pending` 还是平台外 `import-knowledge`，服务端回执都会在 `imported` 中列出新写入待审的 ID、在 `skipped` 中列出已存在且标题与正文完全一致的 ID：

- `status: "pending"` 仅在 `imported` 非空时出现，且仅适用于 `imported` 中的 ID；
- `skipped` 项保持原审批状态不变，回执不表示其审批状态；
- 复用已有 ID 但标题或正文不同时，服务端会直接拒绝。

实时页面表单填写与保存流程见[知识抽取流程](extraction.md)。
