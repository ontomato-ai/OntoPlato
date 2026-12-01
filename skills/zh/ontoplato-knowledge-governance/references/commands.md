# 命令参考

每条命令接受单个 JSON 对象（内联 JSON 或 `@file`）并输出 JSON。

| 命令 | 参数说明 |
| --- | --- |
| `read-input` | `{}`；读取并登记当前用户的原始消息作为抽取来源 |
| `import-knowledge` | `items`：`{id, title, text, sourceIds, tags?}` 数组。平台内返回实时表单所需的 `items[].page`、`mode`、`form` 及更新用 `id`；平台外按稳定 ID 导入待审记录。 |
| `import-pending` | 同上。在无页面工具的平台运行中，经明确要求时通过当前治理窗口写入新建待审记录。 |
| `read-knowledge` | `query?`、`id?`、`index?`、`offset?`、`maxChars?`（1000–20000）；首次从 `{}` 开始 |
| `read-ontology` | 分页参数同 `read-knowledge` |
| `search-history` | `query?`、`agentId?`、`from?`、`to?`、`offset?`、`limit?`（1–100）；首次从 `{}` 开始 |
| `read-history` | `hostId`、`runId`、`offset?`、`maxChars?`（1000–20000） |
| `read-evidence` | `hostId`、`runId`、`artifactId?`、`offset?`、`maxChars?`；读取运行时消息与产物 |
| `collect-turn-artifacts` | 参数同 `read-evidence`；仅读取已有运行时消息与产物，不采集日志 |
| `read-work-record` | 分页参数同 `read-knowledge` |
| `update-work-record` | 可选 `summary`、`notes`、`reviewedKnowledgeIds`、`issues` |

来源登记随对应读取自动完成，切勿用文件名或显示标签冒充宿主返回的来源 ID。`issues` 中每条问题保留 `id`、`title`、`category`（`ontology`/`knowledge`/`data`）、`status`（`proposed`/`pending`/`confirmed`）、`problem`、`before`、`after`、`basis` 与 `sourceIds`。未知请求字段会被拒绝，报错后请修正参数而非忽略失败。

历史检索返回记录列表与 `nextOffset`；时间边界为 ISO 时间戳（`from` 含、`to` 不含），每条记录提供后续读取所需的 `hostId` 与 `runId`。仅返回用户问题、最终答复与产物，不含反馈与人工标注。

无页面工具的平台运行中，完成来源登记后可执行：
`node <this-skill>/scripts/governance.mjs import-pending @work/arguments.json`。
服务端回执在 `imported` 中列出新写入待审的 ID、在 `skipped` 中列出已存在且标题正文一致的 ID；`status: "pending"` 仅对 `imported` 生效，跳过项保持原状态，复用已有 ID 但内容不同会被拒绝。实时页面表单流程见[知识抽取流程](extraction.md)。
