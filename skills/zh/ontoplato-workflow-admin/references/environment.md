# 连接、域开通和账本配置

## 连接方式与前置条件

- **业务库类型与类名格式前提**：对象类名须符合当前域所配业务库适配器的命名规范（例如域的业务库配置为 `m3` 时，类名须符合其 `/...` 路径格式；使用常规 SQL 风格类名须先确认域业务库已配置为关系型数据源）。
- **多数据源生效边界**：通过 `praxis-multisource-save` / `datasource-multi` 保存 `multiSource` 后，下一条查询会读取最新配置，不需要重启数据引擎。内置 Praxis 账本使用 `ledger.builtin=true`，由数据引擎服务端在保存时通过内部通道解析并加密保存 `ontopraxis_reader_<domainId>` 连接（读出时打码）；自定义账本仍由调用方提供连接。
- 下文 `<this-skill>` 表示本技能 `SKILL.md` 所在目录；JSON 参数支持内联 JSON（`{...}`）、文件路径（`file.json`）或 `@file.json`；所有写命令均支持 `--dry-run`（纯本地打印请求，不登录、不访问服务端、不落库）。
- 端点配置（以平台前端基础地址 `ONTOMATO_URL` / `<envUrl>` 如 `http://host:3000` 为准，缺省时回退读取当前目录或技能目录 `application.yml`）：
  - `ONTOMATO_ONTOLOGY_URL`（或 `OA_BASE`）：数据引擎入口，默认 `<envUrl>/api/data-query`；
  - `ONTOMATO_PRAXIS_URL`（或 `PRAXIS_BASE`）：Praxis 入口，默认 `<envUrl>/api/praxis`；
  - 仅在用户名 + 密码模式下可配置 `OA_AUTH`（默认 `<envUrl>/api/data-query/sso` 或部署指定的认证入口）。
- 认证方式（无默认账号；优先级：平台托管回调 `ONTOMATO_EXECUTION_CALLBACK` > 命令行参数 `--token` / `--api-key` / `--user`+`--password` > 环境变量 `ONTOMATO_API_KEY` > `ONTOMATO_TK` > `OA_CODE`+`OA_PASS`+`OA_DOMAIN` > `application.yml`）：
  1. **OntoPlato API Key**：`ONTOMATO_API_KEY`（兼容 `OA_API_KEY`）或 `--api-key <key>`；
  2. **平台 token**：`ONTOMATO_TK`（兼容 `OA_TOKEN`）或命令行 `--token <tk>`；
  3. **用户名 + 密码**：`OA_CODE` + `OA_PASS` + `OA_DOMAIN` 或 `--user` / `--password` / `--domain`。
- 在平台 Agent 运行时内，宿主会自动注入回调地址与凭据；平台外运行时配置环境变量或 `application.yml` 即可，命令用法完全一致。

```bash
node <this-skill>/scripts/client.mjs ping
node <this-skill>/scripts/client.mjs me
node <this-skill>/scripts/client.mjs subjects
```

`ping` 连不上时先排查服务环境，不要继续修改流程定义。

---

## 业务库 + Praxis 账本 `multiSource`

- **域开通自动完成**：新域创建后，OntoPlato 后台自动调用 Praxis 内部开通接口写入全局注册表、创建 `ledger_<domainId>` schema 并热加载；不要新增域环境变量，也不要重启 Praxis。

新域等 `domain-praxis-check` 返回 `ok=true` 后再接入账本。

OntoPlato 的 `multi` 适配器将业务对象路由到业务库，将 Run / Case / NodeInstance / NodeTransition / WorkItem / Artifact / Agent 执行与人工决定路由到 Praxis 账本库 `ledger_<domainId>`。

```bash
node <this-skill>/scripts/client.mjs domain-praxis-check <domainId>
node <this-skill>/scripts/client.mjs praxis-multisource-save @praxis-multisource.json
node <this-skill>/scripts/client.mjs praxis-multisource-check
```

完整载荷、13 个只读视图、连接约束与跨源验收见[业务库与 Praxis 账本 multiSource](praxis-multisource.md)。核心要点：

- `business` 源可写（`readOnly=false`）；`ledger` 源必须只读（`readOnly=true`）且使用数据库只读 `reader` 角色。
- 内置 Praxis 账本只声明 `{"builtin":true}`；真实 `jdbcUrl`、reader 角色和密码由数据引擎服务端在保存时解析并加密落盘（读出时打码），不得写入 skill 配置。
- 最新 Praxis 账本包含 **13 个只读视图**：`workflow_run`、`workflow_case`、`step_run`、`node_instance`、`node_transition`、`work_item`、`artifact`、`approval_decision`、`model_decision`、`context_assembly`、`assignment_request`、`agent_execution_request`、`agent_mailbox_item`（Workflow v2 主链是 `node_instance/node_transition/work_item/artifact`，Agent 执行看 `agent_execution_request/agent_mailbox_item`，不要沿用旧的 5/7 视图清单）。
- 每个本体类只能路由到一个源，不可重名或嵌套 `multi`；跨源不能 JOIN，需先按 `workflow_run.acts_on_class` / `acts_on_id` 查 Run，再查业务对象。
- 保存 `multiSource` 后无需重启；后续查询、Action 和 DSL 会使用新配置。

- 建域时须在 `domain-create` 中显式传入 `adminPassword`（脚本拉取实例公钥加密传输），平台不再设置固定默认密码。
- 跨源不能 JOIN；保存 `multiSource` 后直接验收全部 13 个账本视图与 21 条 Praxis 本体关系（Workflow v2 主链为 `node_instance/node_transition/work_item/artifact`，Agent 执行看 `agent_execution_request/agent_mailbox_item`，勿沿用旧 5/7 视图清单）。
