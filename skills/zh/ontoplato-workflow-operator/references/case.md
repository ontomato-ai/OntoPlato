# 临时流程与清理

平台无原生“临时流程”对象，通过 `DRAFT → ACTIVE → 运行 → 停用 → 删除` 实现；**优先使用 `temporary: true` + `runClassName: "workflow_case"` + `caseScoped: true`**，确保不产生角色级全局授权，仅当前 Case 承办人可执行：

```bash
# 保存并激活临时流程（--draft 仅存草稿；--run 立即起 Run；--no-auto 建 Run 不自动 tick）
node <this-skill>/scripts/client.mjs temp-save tmp.json --run '{}'

# Case 读写与结案
node <this-skill>/scripts/client.mjs case <runId>
node <this-skill>/scripts/client.mjs case-submit <runId> '{"cpu":2,"memory_mb":8192,"disk_mb":204800,"os":"centos"}'
node <this-skill>/scripts/client.mjs case-fill <runId> '{"host":"dev-02","ip":"192.0.2.12"}'
node <this-skill>/scripts/client.mjs tick <runId>
node <this-skill>/scripts/client.mjs case-close <runId>

# 停用并删除临时流程（已冻结的 Run 与 Case 记录保留在 Praxis 账本）
node <this-skill>/scripts/client.mjs temp-clean <workflowId>
```

- **`caseScoped: true` 语义**：激活时**绝不写入角色级 `role × action` 全局授权**，仅允许当前 WorkItem actor 通过 Praxis 办理；同角色其他成员直调 `run`、`decide-item` 或兼容 `decide` 均被拒绝。
- `case-submit` 仅 `requester` 可调；`case-fill` 与 `case-close` 仅 `requester` 或当前 `assignee` 可调；`locked` 字段始终以 Case `payload` 为准，办理人不可覆盖；结案后 Case 不可再写。
- `temp-save` 需要当前账号具备新建/激活流程权限（`CREATE` / `workflow.lifecycle.change`）；无权时先由管理员处理。
- 一次性流程用完后按约定清理本次创建的流程。核对 `temp-clean` 的 `deactivated` 与 `deleted`。返回仍为 ACTIVE 时停止删除。已冻结的运行与 Case 记录保留。
