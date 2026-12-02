# Ontopraxis

本体平台的执行面：Trigger Scheduler、Workflow Engine、Agent Harness 的共享执行内核。
本文件只记录当前已落地的部分（阶段一），不把规划写成实现。

与 Ontomato 的接口契约、身份/授权、数据模型和扩展点，见
[`docs/ontomato-integration.md`](docs/ontomato-integration.md)。

## 已实现

- Workflow → 冻结模板编译（`src/compiler.ts`）：按 Action 的 `approvalMode` 与步骤
  `actionType` 派生 `fixed` / `human`，只有显式 `model` 才是 model 步；模板带内容哈希。
- Run Ledger（`src/ledger.ts`）：`workflow_run`、`step_run`、`approval_decision`、
  `model_decision`、`context_assembly`，外加只追加的 `run_event`。
- 执行引擎（`src/engine.ts`）：fixed 步以申请人身份执行，调用方不是执行主体时自动暂停在
  `waiting`（`assignedTo = actor`），待执行主体携带自身凭据调用 `POST /runs/:id/tick` 继续；
  human 步等待决定，决定后仍由引擎以决定人凭据调用 Action 回写业务对象（批准与驳回都回写），再收口 Run。
- 指派（`src/assignment.ts`）：把「指派动作 / 候选人解析 / 指派策略」拆开。动作与候选人
  解析在这里各做一次，策略不在产品里——调用方选好人，再把名字传进来。详见下文「指派」。
- 能力提供者（`src/provider.ts`）：只经 Ontomato 的 HTTP 接口读写，不持有业务库连接，
  不保存任何平台用户密码，也不调用 `/api/auth/doLogin`。在线请求一律透传调用方自身的
  `tk` 或 `X-API-Key`；后台自动派单步骤（声明 `executionPrincipalId` 的 `rule`/`agent`）
  按流程坐标向 `data-engine` 内部接口申请该成员的后台内部 API Key。
- HTTP（`src/server.ts`）：`/runs`、`/runs/:id`、`/runs/:id/tick`、`/runs/:id/acts-on`、
  `/steps/:id/decide`、`/steps/:id/assign`、`/steps/:id/candidates`、`/subjects`、`/inbox`、
  `/workflows/:id/template`（所有业务读/写接口均校验调用方 `tk` 或 `X-API-Key` 并核对域归属）。
- 单进程多域（`src/domains.ts`）：一个 Praxis 进程可同时服务多个 Ontomato 域。集合类接口
  （`/runs`、`/inbox`、`/subjects`、`/workflows/:id/template`）用
  `X-Ontomato-Domain-Id` 选择域；Run/Step 资源接口由 `control.run_index` /
  `control.step_index` 自动解析所属域，并拒绝与请求头不一致的跨域访问。
- `actsOn` 是引用属性：`acts_on_class` / `acts_on_id` + `acts_on_refs`，没有跨库边。

## 存储隔离：一个域一个 schema

Ledger 不进业务库，也不走 Ontomato 的 `createClass`。Praxis 自己拥有存储与迁移。

OntoPlato 把 Praxis 作为 `apps/praxis` 应用交付，数据库与平台共用（`POSTGRES_DB`，默认 `ontoplato`），
隔离靠 schema 而不是靠独立数据库：

```
ontoplato (database, shared with the platform; configurable via POSTGRES_DB)
├── control                     # 域注册表、域→schema 映射、run/step 索引、迁移记录
├── ledger_<domainId>/
│   ├── _workflow_run           # 基表，写入目标
│   ├── _step_run
│   ├── _approval_decision
│   ├── _model_decision
│   ├── _context_assembly
│   ├── _run_event              # 只追加
│   └── workflow_run / step_run / approval_decision / model_decision / context_assembly
│                               # 只读视图，Ontomato 的对象类映射到这些名字
└── ledger_<nextDomainId>/
```

- **schema 就是隔离边界**：查询一律带 schema 限定，传错 id 会报“不存在”，不会读到别的域。
- **一个进程可服务多个域**：每个域的 provider 与 assignment worker 隔离；不缓存平台用户
  token 或候选人目录，每次请求实时向平台验权；数据库仍按 schema 隔离，不增加 `domain_id` 业务字段。
- **对外名字不带域**：Ontomato 的类名始终是 `workflow_run`，域信息只在连接串的
  `currentSchema` 里。问数的 Agent 不需要知道“域”存在。
- **写保护有两层**：multiSource 把 ledger 源标为 `readOnly`，每个域的独立 reader 角色
  只拥有 ledger 视图的 `SELECT`，基表与 `control` 均被拒绝。

## 开通一个域

域的运行配置存放在 `control.praxis_domain`（仅保存域非密元信息与账本只读角色配置，
敏感字段由 `ONTOPRAXIS_SECRET_KEY` 加密，绝不保存任何平台用户账号或密码）。
Ontomato 创建域后调用内部开通接口，Praxis 会立即建 schema、跑迁移、创建独立 reader
角色并把域加入运行时，不需要重启。

```bash
curl -X PUT 'http://127.0.0.1:18600/internal/domains/566158698250000' \
  -H 'content-type: application/json' \
  -H "x-ontopraxis-admin-token: $ONTOPRAXIS_ADMIN_TOKEN" \
  -d '{}'
```

接口是幂等 `PUT`。未指定 `readerRole` 时按域名派生，未指定 `readerPassword` 时随机生成；
首次生成的值只在该次响应中返回。`DELETE /internal/domains/:id` 只停用运行时并保留 schema。
其他 Praxis 实例通过 `ONTOPRAXIS_DOMAIN_REFRESH_MS` 定时对账，不需要重启。

```bash
pnpm migrate --domain <ontomatoDomainId>
```

该兼容命令会：建 `ledger_<domainId>` schema、跑 `migrations/ledger/*.sql`、登记
`control.ledger_domain`，并按 `ONTOPRAXIS_READER_ROLE` / `ONTOPRAXIS_READER_PASSWORD`
建/改只读角色、重授权，可重复执行。5.0 单域环境仍可用 `ONTOMATO_DOMAIN_ID` 启动；
只有一个域时请求头可以省略。

开源版的域 id 是 `1`，schema 就是 `ledger_1`；企业版是 `ledger_429578005950000` 这类长 id。
两者可并存，`control.ledger_domain` 本来就按域登记。

然后在 Ontomato 该域执行 `businessConfig/useMultiDataSource`，把业务类路由到 `business`、
把 5 个 Ledger 类路由到 `ledger`，连接串写（库名与平台相同，只换 `currentSchema`）：

```
jdbc:postgresql://127.0.0.1:5432/ontoplato?currentSchema=ledger_<domainId>
```

## 指派：谁是这一环的人

三件事必须分开，否则“换一个派单策略就要改产品代码”：

| | 归属 | 谁实现 |
|---|---|---|
| 指派动作（把 step 钉到某主体） | `src/assignment.ts` + `assigned_to` 列 | 产品代码，一次 |
| 候选人解析（流程步骤 → 实时候选主体） | 平台 `/workflow/candidates`（以及管理态 `/workflow/subjects`） | 产品代码，一次 |
| 指派策略（负载最小/按从属/轮转） | **Skill** | 不写死 |

### 两个列，不是一个

`assignee` 是定义声明了什么（`role:DEPT_LEADER`、`requester`），属于冻结模板的一部分、参与
模板哈希；`assigned_to` 是这次 Run 实际钉给了谁，不参与哈希——否则同一条流程每换一个人
就会产出不同模板。池状步骤有前者而没有后者，这个空档是**有意义的状态**：它让策略可以稍后
再选人，而不必回头改定义。

### 候选集为空 ≠ 无人可办

开源版没有账户目录，`SubjectDirectory` 恒返回空列表。若把空集当失败，开源版所有流程都起
不来。所以语义定成：

- 有目录、但这个角色没人 → 池是空的，`decide` 拒绝并说明“该角色在域内无成员”；
- 没有目录（开源版）→ 角色约束无从成立，钉子落到部署唯一主体（`ONTOPRAXIS_SINGLE_SUBJECT`）；
  未配置则该步保持池状，`decide` 放行并记 `mode=single-subject`。

`mode` 会写进事件日志：**“因为没有目录而放行”和“因为这个人确实持有该角色”是同一个结论、
不同的证据**，只有后者在迁到有账户的版本后还成立。

### 决定要校验身份

`decide` 在取行锁的同一个事务里校验决定人，先看钉子再看声明；不合格直接拒绝。拒绝会把决策
回滚，但**拒绝这件事本身另开事务写进 `run_event`（`step.refused`）**——谁试过、为什么被拒，
正是审计要问的。

### 调用方怎么用

```bash
# 先问能选谁（必须携带当前域成员的 tk 或 X-API-Key；/subjects 需域管理目录权限）
curl -s '127.0.0.1:18600/subjects?role=DEPT_LEADER' \
  -H 'x-ontomato-domain-id: <domainId>' \
  -H 'tk: <caller-token>'
# -> { candidates: [{principal, displayName, roleIds}], degraded: false, fallback: null }

# 或按运行时步骤查最小候选集（普通参与人即可）
curl -s '127.0.0.1:18600/steps/<stepId>/candidates' \
  -H 'x-ontomato-domain-id: <domainId>' \
  -H 'tk: <caller-token>'
# -> { stepId, stepRef, assignee, assignedTo, roleCode, candidates: [{principal, displayName}], degraded: false, fallback: null }

# 起 Run 时带上钉子；名字不在候选集里会被拒
curl -s 127.0.0.1:18600/runs -H 'content-type: application/json' \
  -H 'x-ontomato-domain-id: <domainId>' \
  -H 'tk: <caller-token>' \
  -d '{"workflowId":"...","requester":"rnd1","assignments":{"s2":"dept_leader1"}}'

# 运行中补钉或改钉（只对未执行的步骤生效；也支持 X-API-Key）
curl -s 127.0.0.1:18600/steps/<stepId>/assign -H 'content-type: application/json' \
  -H 'x-ontomato-domain-id: <domainId>' \
  -H 'x-api-key: <caller-api-key>' \
  -d '{"principal":"dept_leader2","assignedBy":"supervisor1"}'
```

`degraded: true` 是策略必须看懂的一个字段：它表示“这个版本没有目录”，而不是“这个角色
没人”——同一个空列表，含义相反。

## 已知边界

- **跨源不能 JOIN**：`MultiDataSourceAdapter` 明确拒绝跨源的图查询与关系。所以
  “这张单走到哪”是两步查：先按 `workflow_run.acts_on_id` 找 Run，再查业务对象。
  不要指望一条 DSL 同时命中两类。
- **Ledger 类是投影**：保存、删除、写入这些类都不成立；真相在 Ontopraxis。
- **未实现**：Trigger Scheduler、Skill、model 步、Agents/上下文装配的出境判定（表已建，
  但没有写入路径）。`context_assembly` 目前只是空表占位。
- **候选集只在企业版有内容**：开源版 `AnonymousSubjectDirectory` 恒返回空列表，`/subjects`
  会回 `degraded: true`。这是退化实现，不是缺陷。
- **从属关系未接入**：企业版已有 `/organization/snapshot`，但按从属选人仍留在策略侧；
  Ontopraxis 只提供候选集与钉人能力。
- **旧数据**：`public` schema 里保留着切换前的 4 条历史 Run，业务角色无权限访问；确认无
  需保留后可删除。

## 开发

在仓库根安装依赖后，用工作区过滤运行本组件（`dotenv` 读取 `apps/praxis/.env`）：

```bash
pnpm install
pnpm --filter @ontomato/praxis migrate --domain <domainId>
pnpm --filter @ontomato/praxis test          # 需要 TEST_DATABASE_URL 指向可写的测试库
pnpm --filter @ontomato/praxis typecheck
pnpm --filter @ontomato/praxis start
```

根目录另有 `pnpm dev:praxis` 转发到同一入口。部署侧的组件名、镜像与端口约定见
`deploy/`；本包只提供进程与迁移，不持有第二套数据库。
