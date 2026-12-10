# 业务库与 Praxis 账本 multiSource

流程的业务对象留在业务库，Praxis 的 Run、NodeInstance、NodeTransition、WorkItem、Artifact、Agent 执行和人工决定留在 `ledger_<domainId>`。OntoPlato 通过 `multiSource` 同时读取两类对象；不要让账本写回业务库，也不要假设一张 DSL 能跨源 JOIN。

## 最新只读视图

域开通后，Praxis 为当前域授权这些账本视图：

```text
workflow_run
workflow_case
step_run
node_instance
node_transition
work_item
artifact
approval_decision
model_decision
context_assembly
assignment_request
agent_execution_request
agent_mailbox_item
```

`workflow_case` 的主键就是 Run id；`node_instance/node_transition/work_item/artifact` 是 Workflow v2 的执行主链；`step_run/assignment_request` 是固定步骤兼容投影；`agent_execution_request/agent_mailbox_item` 记录 Agent 执行与拉取式待办。它们都是只读视图，写入真值仍由 Praxis 自己的迁移和账本逻辑完成。

本体的对象类名必须与视图名一致，主键 `id` 为字符串。Praxis 开通 schema 和 reader 权限，不自动创建 OntoPlato 的本体类。

## 保存配置

先确认域已开通：

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
```

再保存双源。`businessClasses` 必须是当前域里已经存在的业务对象类：

```bash
node <this-skill>/scripts/client.mjs praxis-multisource-save '{
  "business": {
    "label":"业务库",
    "adapterType":"postgresql",
    "connection":{
      "url":"jdbc:postgresql://127.0.0.1:5432/business?currentSchema=public",
      "user":"ontoplato",
      "password":"<业务库密码>"
    }
  },
  "ledger": {
    "builtin": true
  },
  "businessClasses":[
    "leave_request",
    "employee"
  ],
  "relationships":[]
}'
```

客户端会固定生成：

- `business`：`readOnly=false`，业务类都路由到它；
- `ledger`：`readOnly=true`，默认路由到上文 13 个 Praxis 视图；
- 一个类只路由到一个源；两个源不能嵌套 `multi`。
- `ledger.builtin=true` 时，客户端在 `POST /businessConfig/useMultiDataSource` 的 `ledger` 项中只提交 `{"id":"ledger","builtin":true}`（不带连接信息与口令），由数据引擎服务端在保存时通过 Praxis 内部 admin 通道解析当前域的只读连接并按平台方式加密持久化；读出配置时口令照常打码（`******`），明文口令绝不离开服务端，也不会出现在输入 JSON、响应、日志或 skill 文件中。

如果现场还有第三个源或需要特定类集合，可直接使用底层命令：

```bash
node <this-skill>/scripts/client.mjs datasource-multi @multi-source.json
```

底层请求体必须包含 `dataSources`、`classes` 和 `relationships`。`forOntoMap` 用本体 `className`，不是数据库表名；`sourceId` 必须存在。这里的 `relationships` 只把本体关系名映射到源内物理关系或边名（`forOntoMap` / `realEdge`），不改写 ontomap 的 `type`、`fromField/toField` 或 `linkTable*`；多对多定义仍以 `ontoplato-model-builder` 的 `get-ontomap` 结果为准。

## 验证

```bash
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

它检查 `dataAdapter=multi`、两个源都使用已安装的非 `multi` adapter、`business` 源可写、`ledger` 源只读，并核对 13 个账本视图是否全部路由到 `ledger`、13 个本体类与 21 条 Praxis 关系是否都已落盘。历史部署只路由旧 5/7 个类时，这里会明确列出缺少的新 v2 视图。

保存后用对象浏览器或 DSL 分开验证：

1. 查业务对象，确认仍由 `business` 源返回；
2. 查 `workflow_run`，确认由 `ledger` 源返回；
3. 查 `node_instance/work_item/artifact`，确认 Workflow v2 执行视图可读；
4. 查 `agent_execution_request/agent_mailbox_item`，确认 Agent 执行与信箱视图可读；
5. 以业务单 id 和 `workflow_run.acts_on_id` 做两步关联，不写跨源 JOIN。

## 运行注意

- 保存时会先用新定义校验完整 ontomap；失败不落库。
- **`ontopraxis_reader_<domainId>` 凭据来源**：多域模式下 Praxis 开通新域时会自动创建该只读角色并仅授予 `ledger_<domainId>` 视图的 `SELECT` 权限。内置账本使用 `ledger.builtin=true`，由数据引擎服务端在保存时通过内部通道解析并加密保存 reader 连接（读出时打码）；自定义账本才需要调用方自行提供连接凭据。
- 保存配置后不需要重启数据引擎。数据引擎每次查询都会从 `business_config` 读取当前 multiSource 并创建对应 adapter，下一条查询即使用最新连接。
- `readOnly=true` 只跳过 namespace 写入尝试；真正的写保护来自 Praxis reader 角色只授予视图 `SELECT`。
- 连接密码可以掩码回填，不要把真实密码写进技能、日志或报告。
- 账本视图里的 JSON 字段通常是文本，不要按结构化 JSON 直接过滤。

