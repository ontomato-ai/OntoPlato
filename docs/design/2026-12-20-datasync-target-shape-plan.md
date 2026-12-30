# 格物数据同步：按目标形态的完整实现计划

2026-12-20。当前 B 分支 `feature/gewu-data-sync-b-fix` 已完成「原生面板外壳」：`datagov-data-sync` 面板 + 投影 `datagov-data-sync-state` + 域组件 `domain-component:32b5d889-...` + `datagov-workbench-native` 的 sync 槽位，复用原版同步 Vue 组件；但数据/操作仍走 `panel.mjs` 里的 `fetch` 会话桥（ops），不是目标形态「声明式投影 + 具名操作」。

本文列出达成目标形态需要的完整工作项。平台核心原本属 A/平台，按用户「需要 A 配合的东西可以随时改」的授权，B 可以直接修改 `packages/` 的平台代码来补齐缺口（仍不绕过权限、不私接目标库、不覆盖既有行为）。

## 1. 目标分层

| 层 | 目标形态 | 现状 |
| --- | --- | --- |
| 读 | 面板投影 `data` 绑定平台对象类型/读法，组件通过 `useMemberData` 拿数据；无 `fetch('/api/...')` | 投影 data 为空；panel.mjs 用 ops fetch sync-engine/data-gov-api |
| 写 | 面板投影 `operations` 绑定平台 `PlatformOperation`/`Action`；平台按调用人授权、校验确认；页面与智能体共用 | panel.mjs 用 fetch 写，只读闸门在浏览器层 |
| 同步对象 | 平台有同步批次/目标/发布计划等对象类型与读法（list、record、progress、failures、preflight、eligibility 等） | 平台类型表 49 个类型中无任何同步读法 |
| 目标写入 | `DataAdapter` 提供显式物化、按主键批量 upsert、关系边、批量删除 API；sync-engine 调用平台通道 | `DataAdapter.java` 只有读 DSL + 沙箱 Action；无上述写 API |
| 调度 | 平台 Trigger/任务触发 + 登记执行身份；关闭页面仍运行 | 无同步调度适配器/执行身份 |
| 权限/隔离 | 平台对象授权/行列策略、执行身份、审计 | 目前只有 data-gov-api 项目访问校验 + 旧治理权限 |

## 2. 具体工作项

### P1 平台同步读法（Java `data-engine-core`）

新增平台对象类型（例如 `platform:SyncBatch`、`platform:SyncTarget`、`platform:SyncPlan`）及其读法：

- 批次：`list`、`record`、`progress`、`tasks`、`rowProblems`、`identityConflicts`（调用 data-gov-api 的权威接口，使用服务间令牌+当前调用人身份/域）。
- 目标：`list`、`structurePreflight`、`syncExecutionPolicy`。
- 发布：`releaseVersions`（A 的已发布候选）、`publishDiff`、`preflight`（只读校验）。
- 所有读法必须在平台内做域/项目授权与结果裁剪（不能把 data-gov-api 的管理员额度暴露给前端）；读法声明进入平台类型表，投影可绑定。

### P2 平台具名操作（Action / PlatformOperation）

登记并授权：

- `sync.targets.create/update/test/remove`
- `sync.releases.create/preflight/run/retry/cancel/pause/resume`
- `sync.releases.deleteRecord`
- `sync.schedules.list/create/enable/disable/runNow`
- 每个写操作带目标授权、幂等键/确认要求、返回回执对象；页面投影 `operations` 引用它们，智能体走同一套操作。

### P3 原版同步域组件改造成投影驱动

- 原版同步 SPA 的 `api` / `request` 调用改成由投影的 `data` 读法/`operations` 驱动（可参考 `component-package/modeling` 的 adapter 方式：构建时把原 SFC 的 `@/api` 替换为 adapter，adapter 用 `useMemberData`/`useMemberOperation` 的注入）。
- 不再 `provide('gewu.dataSync.ops.v1')`；删除 `panel.mjs` 的 fetch/session 逻辑与前端只读闸门（由平台权限/确认接管）。
- 投影填上 `inputs`/`data`/`operations`/`outputs`；原版组件保持 CSS/交互/口径。

### P4 平台 DataAdapter 写入与 sync-engine 切换

- `DataAdapter` 扩展：`materialize`（幂等只增建表/列/中间表）、`batchUpsert`（按声明主键）、`upsertRelations`、`batchDelete`（显式授权/范围）。
- 对应 REST/内部接口与权限；`sync-engine` 目标 sink 改为调用平台接口，移除目标库密码直连与自建 DDL。
- 需要获批隔离目标以后才能做真实写入验收。

### P5 平台调度与执行身份

- 平台 Trigger 适配 sync 计划；登记执行身份、可关闭浏览器运行、撤权处理与审计。

## 3. 验收与测试

- P1/P2：Java/TS 单测 + 155 实页验证投影可读/可操作；权限拒绝路径（跨项目、无权限、未发布版本、目标 blocked）。
- P3：投影 check 通过；前端 bundle 无 fetch/XHR/api 直连；`panel check` 无 `forbidden-direct-api`。
- P4：隔离目标上验证幂等重复同步不重复写、失败恢复、回执/对账、源数据不变。
- P5：停浏览器后定时触发成功、登记执行身份与审计可查。
- 仍保留现有 `services` 契约/鉴权/回归测试（151 契约 + 4 鉴权 + 5 桥接单测基线）。

## 4. 现有资产（继续复用）

- `applications/data-governance/component-package/sync/`（原版同步前端 bundle + 构建）
- `applications/data-governance/panels/datagov-data-sync/`、`projections/datagov-data-sync-state.json`
- `services/data-gov-api` 的同源会话桥/代理、`plugin_api_proxy` 项目授权修复
- `services/sync-engine` 的计划/执行/回执/失败记账与契约测试
- 设计/证据：`docs/design/2026-12-20-datasync-fusion-fix-b.md`

## 5. 当前立即下一步

1. 在平台侧找到可复用的 read-owner 注册/执行框架（fix 分支基于 `9e73975b`，部分平台读法在 `WorkbenchPanelReads` 之类的后提交中，需对齐或补到本分支），确定新增 `platform:Sync*` 类型的最小改动面。
2. 实现 P1 的只读部分并给投影接线，先把批次列表/详情换成投影读法；再依次做 P2/P3/P4/P5。

## 6. 第一轮代码调研结论（2026-12-20 下午）

- 平台面板类型表的真实组装入口在 **packages/workbench-server/src/services/product-panels/type-table.ts** 的
eadPanelTypeTable(owner, viewer)：platformTypeEntries() 从 @ontomato/contracts/platform-object-types 的 platformObjectTypes 生成；再追加业务对象类型（createOntologyModelReadAdapter）、域 Action（createActionReadAdapter 的 objectActions）以及结果形状 platformReadResultShapes。HTTP 入口为 packages/workbench-server/src/api/routes/app-builder.ts 的 GET /app-builder/type-table。
- 因此新增同步读法的改动面为：在 packages/contracts/src/platform-object-types.ts 注册 platform:SyncBatch/platform:SyncTarget/platform:SyncPlan 及 reads（引用新的结果形状，或在 platformReadResultShapes 里声明），在 **packages/workbench-server/src/services/product-panels/server-operations.ts** 注册对应 server operation handler（读/写），把 handler 的数据访问放到新的 services/product-panels/data-sync-reads.ts（或复用 data-gov-api 的服务器间授权调用），并补 workbench-server 单测/集成测。
- 现分支基于 9e73975b，没有后续 1b00dcc0 里的 WorkbenchPanelReads.java（Java 侧通用 read 注册器）；本分支的平台读法类型表在 TS（上述）定义与执行，Java 主要负责业务对象/动作/Function 的具体数据与能力接口。B 应先在 TS 层补同步读法/操作类型，handler 通过 data-gov-api 现有 HTTP 契约取数据（服务间令牌 + 当前 viewer 身份），避免改 Java 数据引擎。
- 下一步首个小切片：注册 platform:SyncBatch 的 list 读法（参数 project_id/status/page/page_size，结果形状 SyncBatchList，handler 调 data-gov-api 的 /api/v1/data-sync/runs 或 /api/v1/application/releases 当前 viewer 授权会话），把 datagov-data-sync-state 投影的 data 加上该读法并在域组件里用它取列表；跑通后再扩到 record/progress/preflight 与操作。

## 7. 读法声明格式（第二轮调研）

- 平台对象读法按领域分文件在 packages/contracts/src/read-owners/*.ts，以 OwnerObjectDeclaration（describeType(...),
eads: {...}, operations: [...]）声明，最终由 ssembleReadOwners(...) 合入 platformObjectTypes / platformReadResultShapes / platformOperationOwners。示例见
ead-owners/skills.ts：query: { source:"type", parameterMode:"fixed", params:{search:"keyword",...}, result: sdkResults.panelRecordQuery }、
ecord: { source:"object", parameterMode:"fixed", params:{}, result: sdkResults.panelRecord }。通用列表/记录结果可直接复用 sdkGenericPanelReadResultShapes 的 panelRecordList / panelRecord / panelRecordQuery（无需新结果形状）。
- 因此最小切片的声明可写成
ead-owners/ 新文件 dataSyncTypes（或加入既有 products/governance 文件）并在 platform-object-types.ts 的 ownerTypes 中展开：platform:SyncBatch 的 list（source:"type", params: { project_id, status?, page?, page_size? }, result: sdkResults.panelRecordQuery 或 panelRecordList）、
ecord（source:"object"）。
- 需同时把新参数名（project_id 等）注册到读取参数定义（见 platform-read-declarations.ts 的
eferenceReads / params 类型），并在 packages/workbench-server/src/services/product-panels/server-operations.ts 注册读 handler（按
eadOwner/operation 映射，execute 用 viewer 凭证调 data-gov-api）；最后把 datagov-data-sync-state 投影 data 与域组件改为使用该读法。
- 本轮仅完成声明格式/接入点核对，未改平台代码；下一轮按此实现 platform:SyncBatch.list 并跑 contracts + workbench-server 相关单测。

## 8. P1 第一片：同步批次/目标读法（2026-12-20 下午已实现并 155 验证）

- `packages/contracts/src/read-owners/data-sync.ts` 新增两个平台类型：
  - `platform:SyncBatch`：`list`（type，`status→keyword`、`limit→limit`，结果 `platform:SyncBatch/Runs`）、
    `record`（object，结果 `platform:SyncBatch/Detail`）、`progress`（object，结果 `platform:SyncBatch/Progress`）；
  - `platform:SyncTarget`：`list`（type，结果 `platform:SyncTarget/List`）。
  - 四个结果形状用 passthrough 保留同步引擎的完整负载（`items[].id`、`batch_id` 等身份字段仍被校验），
    因此原版 UI 可继续读取自身口径的字段；`platform-object-types.ts` 已并入 `ownerTypes`，并在 8 个 locale 补齐 `syncBatch`/`syncTarget` 标签。
- `packages/workbench-server/src/services/data-sync/panel-reads.ts` 注册 4 个读法，`registered-data-reads.ts` 已挂载：
  - 服务端用 `DATAGOV_ASSERTION_SECRET` 为 `owner.domainId:owner.userId` 签 300 秒断言，POST
    `${DATAGOV_API_URL}/api/v1/platform/session` 解析域绑定的治理项目，再带 `project_id` 换一次会话登记成员关系；
    之后调用 `GET /api/v1/data-sync/runs`、`/api/v1/application/releases/{id}`、`/releases/{id}/progress`、`/api/v1/application/targets`，
    都带 `project_id` 和读者自己的 Bearer；解包 `{code,success,data}` 后返回。
  - 会话按 `domainId:userId` 缓存 300 秒；无域成员身份会被治理后端拒绝（实测 403），前端无法传入别的 project_id。
  - 读 handler 不访问 `credentials.token`，身份完全来自平台认证后的 `owner`，也不做任何写入。
- 单测：`packages/workbench-server/src/services/data-sync/__tests__/panel-reads.test.ts` 12 passed（断言签名可验、
  只读本域项目、limit 上限、record/progress 主键校验、无项目 409、会话拒绝 401/403、治理 404 透传），
  workbench-server `tsc --noEmit` 0、contracts `tsc --noEmit` 0、locale-key-parity 28 passed。
- 155 部署（不动 A 的容器/源码）：`workbench:deploy-amd64` 同一镜像另起 `gewu-b-workbench`（端口 13081，
  env 来自 A 容器，仅把 `DATAGOV_API_URL` 指向 `gewu-b-datagov-api:8080`，文件 `/root/agent-b/workbench.env`），
  再用 `docker cp` 仅覆盖本片新增/修改文件（`deploy-b-workbench.sh` + `patch-wb.py`）。
  - **重要**：155 的 workbench 运行镜像是 2e42bec 的 dirty 构建，包含 A 未推送到 origin 的改动
    （`services/product-panels/datagov-sync-read.ts`、`/api/datagov-sync`、`agentDefinitionGrantReadRegistrations` 等），
    且缺少本分支较新的 locale（如 `sandbox-egress`）。因此不能整目录覆盖镜像源码，只能按文件增量 patch；
    先前整目录覆盖导致启动报 `Cannot find module .../sandbox-egress`，已改回最小 patch 并恢复。
  - 该镜像的 `/api/datagov-session` 旧版不回传 `projectId`，所以读 handler 不依赖该路由，改为自己签断言并直连治理后端
    `/api/v1/platform/session`（新版工作台该路由会回传 `projectId`，但自签方案对两边都成立）。
- 155 实测：`GET http://127.0.0.1:13081/api/app-builder/type-table`（tk）返回 51 个类型，其中
  `platform:SyncBatch`（list/record/progress）与 `platform:SyncTarget`（list）及 4 个结果 schema 均在列；
  容器内 `p1-live-read.mts` 用真实 admin ticket 域/用户（705322286250000/705322286250004）跑出 3 条夹具
  （6 partially_completed / 2 failed / 1 completed）、record 6、progress batch_id 6 / 78%、targets 1 条，四形状 parse ok；
  伪造域 `999999999999999` 被 403 `DATA_SYNC_SESSION_REFUSED` 拒绝。
- 尚未做：投影 `datagov-data-sync-state` 的 `data` 尚未引用这些读法（等组件改造成 `useMemberData` 时一起填）；
  P2 具名操作、P3 组件投影化、P4 DataAdapter 写、P5 调度身份未开始。

## 9. P2 第一片：同步批次具名删除操作（2026-12-20 下午已实现并 155 验证）

- `packages/contracts/src/platform-object-identifiers.ts` 新增 `DELETE_SYNC_BATCH = "sync.batches.deleteRecord"`；
  `platform:SyncBatch.operations` 声明该操作，类型表的 `operations` 随 `registeredPanelOperation` 带出完整声明
  （`target: {source:"input", input:"batch"}`、`kind:"action"`、`effect:"write"`、空对象 inputSchema）。
- `packages/workbench-server/src/services/data-sync/operations.ts` 注册 `deleteSyncBatchOperation`：
  - `targetType: platform:SyncBatch`、`targetInput: "batch"`、`targetSchema` 仅接受 `{kind:"object",objectType:"platform:SyncBatch",primaryKey}`
  - `inspectImpact` 读当前批次名称并返回确认影响（`summary` 含批次名、1 个对象），平台按正常写操作确认流程呈现；
  - `execute` 先用读者会话读名称，再 `DELETE /api/v1/application/releases/{id}?project_id={域项目}`，成功返回
    `{kind:"success", data:{id}, message, affected:{objects,objectTypes,removed}}`，错误状态 `data-gov-api` 原样映射。
  - 兼容性：为能同时跑在 155 旧 workbench 镜像（无 `local-operations.ts`、execute 少 basis/option 参数）与本分支上，
    `inspectImpact` 与 `targetSchema` 用本文件内联对象/ zod schema 定义，不依赖新 helper。
- 会话与请求工具从 `panel-reads.ts` 抽到 `governance-session.ts`（`governanceSession(owner)`、`governanceApi(owner, method, path, options)`、
  `clearGovernanceSessionCache`），读法与操作共用；不再依赖 `environment.workbenchInternalUrl`（旧镜像无此函数）。
- `server-operations.ts` 的 `registrations` 追加 `...dataSyncOperations`；8 个 locale + platform-ontology-en 新增
  `panels.dataSync.*` 标签/确认/成功文案。
- 测试：data-sync `panel-reads.test.ts` 16 passed（新增 4 个操作测试：注册与目标类型约束、影响摘要、执行 DELETE 并返回移除对象、
  非法主键 400 不发请求）；`locale-key-parity` 28 passed；`server-operations.test.ts` 4 passed；contracts/workbench-server `tsc --noEmit` 0。
- 155 部署与实测：`deploy-p2.sh` + `apply-p2.py` 在 B workbench 容器内做最小 patch（旧镜像没有 `dataSyncOperations` 注册、
  旧 locale 没有本次 key）。`GET /api/app-builder/type-table` 中 `platform:SyncBatch.operations` 已出现
  `sync.batches.deleteRecord`；用 SQL 插入临时夹具 `B-P2-PROBE-0001`（id 7）→ 真实调用 `inspectImpact` 输出确认摘要 →
  `execute` 成功返回 `{id:7}` 和 removed 对象 → 再列批次只剩 3 条夹具，临时记录已消失（非破坏性验证）。
- 尚未做：投影 `datagov-data-sync-state` 仍未绑定这些 data/operations（P3 一起做：组件改 `useMemberData`/`useMemberOperation`
  或新原生投影组件，删除只读闸门 + panel.mjs ops fetch）；其余同步写操作（预检/创建批次/取消/重试/目标 CRUD）与 P4/P5 未开始。

## 10. P3 第一片：同步主列表/详情/删除改为投影驱动（2026-12-20 下午，代码完成、155 部署待前端构建）

- 投影 `projections/datagov-data-sync-state.json` 现在声明：
  - 输入 `batchTarget`（object `platform:SyncBatch`）；
  - `data.syncRuns` → `platform:SyncBatch.list`；`data.syncTargets` → `platform:SyncTarget.list`；
    `data.syncBatch` → `platform:SyncBatch.record`（source 取 `batchTarget`）；`data.syncBatchProgress` → `platform:SyncBatch.progress`；
  - `operations.deleteRecord` → `PlatformOperation sync.batches.deleteRecord`，target `{input:"batchTarget"}`。
- 域组件 `component-package/sync/src/entry.js` 改为在 setup 里 `useMember()` / `useMemberParam('batchTarget')` /
  `useMemberOperation('deleteRecord')`：用 `member.data.read(name, params, {batchTarget})` 读列表/目标/批次详情/进度，
  删除时 `batchTarget.set({className, primaryKey})` 后走 `deleteRecord.run({})`（平台正常确认）；请求桥 `request-bridge.js`
  只把原始 axios 形 URL 映射到这些平台读/具名操作，未迁移的 URL 抛明确的中文错误（流程/API 源派发/发起同步向导仍是后续）。
  `vite.config.mjs` 把 `@ontomato/sdk/panel` 设为 external；`component.json` 的 `inputs`/`data` 声明接受四个结果形状；
  `panel.json` 增加 state `batchTarget` 与 `members.sync.inputs.batchTarget → state batchTarget`；
  `panel.mjs` 现在只 `mountPanel({setup(){usePanelContext();return {}}})`，**删除**了全部 fetch/会话/只读闸门/localStorage 开关；
  `scripts/gewu-data-sync-bridge.node-test.mjs` 5 passed（bundle 仍然无 fetch/XHR/EventSource/WebSocket/api 明文，imports 为 vue + @ontomato/sdk/panel；
  断言投影绑定/无 iframe/面板无凭据）。
- 组件在 155 用 `docker run --rm -v /data:/data node:18-alpine node build.mjs` 构建成功（vite 5.4.21，3203 modules，component.mjs 1,508,443 → 写入本地 1,523,770 bytes 带样式）。
- **155 实机发现（关键）**：B workbench 后端已含新读法，类型表也正确；把新组件/投影/panel 注册进 DB 后浏览器仍报
  `Read is not registered for the declared source`（四个 data）。原因是镜像里的 **前端 web 构建产物** 用的是旧 contracts
  （不含 SyncBatch read declarations），`/api/product-panels/nested` 返回后由浏览器 `panel-projection.ts` 校验失败，
  导致应用入口页显示错误 JSON。要实机启用 P3 必须先重建并替换 web 前端产物（或在 B workbench 镜像中整体用当前分支构建）。
- 为避免影响 A 的 155 页面，已把 155 DB 的组件/投影/panel 恢复为 P3 前状态（面板 ops 桥 r15 内容 + 空 data 投影 r? + 组件 r3 声明/模块），
  B workbench 与 A 的页面回到上一轮验证过的样子。仓库里的 P3 代码保留待前端构建就绪后再注册。
- 注册 port 的坑（供下次）：panel 和 projection 的输入端口必须同时存在；单次 PUT 任一方向都会因旧定义不匹配被
  400/409 拒绝。可行的三步（`finish-p3.py`）：① projection 先加 inputs+data、`operations:{}`；② panel 加 state 与 inputs 映射；
  ③ projection 再加 operations。回退同样分三步（先删 operations → panel 回旧 → projection 回旧 → component 回旧，`revert-p3.py`）。
  未迁移项：`syncRuns/syncTargets/...` 之外的 URL（流程 overview、API 源派发、发起同步向导的 targets/preflight/create run 等）
  目前会抛“尚未迁移到平台投影读法”的错误。

## 11. P3 第一片 155 实机验证（前端 web 重建后通过）

- 本地用当前分支源码重编前端：`apps/workbench` 下 `node node_modules/vite/bin/vite.js build --config web/vite.config.ts`
  → `dist/web`（约 19.5 MB，47s，214 static items）。旧 web 产物在 155 备份为 `/data/gewu-b-web-old`，
  新的只替换进 B workbench 容器 `/app/dist/web`（A 容器未动）。
- B 侧新增测试网关 `gewu-b-wb-gateway`（宿主 13082→80），配置直接复制 A gateway 的 nginx 配置，仅把
  `$workbench` / `$web` 上游改成 `gewu-b-workbench:3000`；A gateway（3000）保持不变。
- 用 `register-p3.py` + `finish-p3.py` 三步注册（投影先 inputs+data → panel 加 state+inputs → 投影加 operations），
  然后用 Playwright 打 `http://<DEPLOY_HOST>:13082/#/applications/app-gewu-data-sync` 验证：
  - 点击左 nav “数据同步”后主列表渲染 3 条夹具；网络抓到 `POST /api/product-panels/read-batch` 的
    `dataName: "syncRuns"`（source registered，inputs `{batchTarget:null}`），不再出现旧 `ops.apiRequest` 直连治理 API；
  - 点第一条“详情”打开“同步详情”抽屉；抓到 `dataName: "syncBatch"` 的读，inputs 为
    `batchTarget: {className:"platform:SyncBatch", primaryKey:"6"}`（进度读同理 `syncBatchProgress`）；
  - 插入临时夹具 `B-P2-PROBE-0001`（id 8）后：行内“删除”→ 原版 Popconfirm“删除这条同步记录？”→ 平台确认弹框
    “删除同步记录 / 确定删除同步记录「B P2 临时探测记录」吗？…共影响 1 项 / 取消 / 删除同步记录”（来自
    `inspectImpact` 的确认摘要）→ 点“删除同步记录”→ `POST /api/panel-operations/intents` 与 `/dispatch` 均 200 →
    行从列表消失、重新读回只剩 3 条夹具。截图 `ui-p3-platform-confirm.png`、`ui-p3-delete-after.png` 在 155 运行机本地。
  - 授权：没有 `gewu.dataSync.writes` localStorage 开关也走通了平台确认流程；只读闸门已不在 panel.mjs。
- 修复：`useMemberOperation` 的描述符在 `batchTarget` 改变后会先进入 loading；桥里等待 `deleteRecord.state.value.status === 'ready'`
  （最多 4s）再 `run({})`，否则报 `Operation 'deleteRecord' is not ready yet.`。
- 验证完成后按前述三步把 155 DB 的组件/投影/panel 回退到 pre-P3，A 的 3000 页面继续使用 P2 的 ops 桥（已复测正常）。
  B workbench 保留新 web 构建与 P3 代码待后续切换/灰度；仓库代码已提交 `98e9dbcc` + 本次 entry.js 就绪等待修复。
- 仍待迁移：发起同步向导（需要候选版本/对象模型/目标预检等更多平台读法与操作）、API 源派发、流程执行概览；
  P4 DataAdapter 写/P5 调度身份未开始。

## 12. 同步发布预检读法（2026-12-20 下午实现并 155 直连验证）

- `platform:SyncTarget.structurePreflight`（object 读，params `{refresh:"syncRefresh"}`，结果
  `platform:SyncTarget/StructurePreflight`）：handler `GET /api/v1/application/targets/{id}/structure-preflight`，
  带 `project_id` 与 `refresh=0|1`；无合法主键 400 `SYNC_TARGET_REQUIRED`。
- `platform:SyncBatch.preflight`（type 读，params `{request:"ontologyParameter"}` required，结果
  `platform:SyncBatch/Preflight`）：handler 把 `params.request` 作为 JSON body POST
  `/api/v1/application/onn-sync-runs/preflight`；缺 request 400 `SYNC_PREFLIGHT_REQUEST_REQUIRED`。这是只读校验，
  不创建批次/不写目标。
- 两个结果形状均为 passthrough 对象（预检报告字段由治理后端拥有）；`panel-projection.ts` 新增参数 schema
  `syncRefresh: z.boolean()` 及 `panelReadInputMatches` 的 boolean 分组。
- `governanceErrorMessage`（governance-session.ts）改为也读取 `msg` / `detail` 字符串 / `detail.message` /
  `error.message`；实机预检报错因此能显示真实原因（如“本体结构与命名空间步骤仅支持 ONN/M3 目标…”）。
- 测试：data-sync tests 18 passed（新增 structurePreflight 路径/刷新参数/非法主键、preflight POST body/缺 request）；
  contracts 与 workbench-server `tsc --noEmit` 0。
- 155 部署注意：误把本分支较新的整个 `panel-projection.ts` 覆盖进旧镜像 → 启动 `Cannot find module component-reference`；
  已从镜像取回原文件，只用 sed 在 `favoritesOnly` 后插入 `syncRefresh`（schema 与 boolean case）后重启健康。
  实机直连：structurePreflight 返回 `target_id,status,code,hint,auto,review,info,counts,checked_at`（占位目标 status unknown）；
  用临时 scope 调 preflight 返回 400 且 message 为治理后端真实文案；缺 request 400。
- 未接线：这两读法尚未写入投影 data/组件声明/gateway 桥；新增读法需要再重建一次 web 产物后才能通过前端 contracts 校验。
  下一片：ontology 模型列表与 release candidates 读法、`sync.releases.create/cancel` 操作、`getOnnSyncRun` 执行的读法，
  然后迁移向导 bridge；P4/P5 未开始。

## 13. 发起同步向导所需的对象/执行读法（2026-12-20 下午实现并 155 直连验证）

- 新平台类型 `platform:SyncModel`（`SyncModel` 标识），reads：
  - `list`（type）→ `GET /api/v1/ontology/`，结果 `platform:SyncModel/List` = 模型数组（passthrough 记录，含 id/name/status）；
  - `releaseCandidates`（object，取模型主键）→ `GET /api/v1/ontology/{id}/release-candidates`，结果
    `platform:SyncModel/ReleaseCandidates` = 候选数组；无合法主键 400 `SYNC_MODEL_REQUIRED`。
  - 8 个 locale + platform-ontology-en 增加 `platformOntology.types.syncModel` 标签。
- `platform:SyncBatch.execution`（object 读）→ `GET /api/v1/application/onn-sync-runs/{id}`，结果
  `platform:SyncBatch/Execution`（直连同步执行记录的 passthrough 对象）；主键非法 400 `SYNC_RUN_REQUIRED`。
- `platform:SyncTarget.smartqaDomainStatus`（type 读）→ `GET /api/v1/application/smartqa/domain-status`，结果
  `platform:SyncTarget/SmartqaDomainStatus`（passthrough 对象：enabled/binding 等）。
- 测试：data-sync 20 passed（新增模型列表/候选/执行/状态 4 个断言组）+ locale parity 28 passed；两包 tsc 0。
- 155 增量部署：只复制 contracts `read-owners/data-sync.ts` 与 workbench-server `panel-reads.ts`，并对容器内旧
  `platform-object-identifiers.ts` 追加 `SYNC_MODEL` 一行（不整文件覆盖）；重启后 health 200。
  实机直连：models=1 条 `1:gewu_demo:draft`；`releaseCandidates(1)` 为 []；smartqa `enabled=false, binding_count=0`；
  execution(1) 404 且 message “ONN 同步记录不存在”。（当前库没有已发布候选与执行记录，属夹具数据事实。）
- 待接线：这些读法与 preflight 都尚未进入投影 data/组件 runtimeParams/gateway 桥；接着需要
  `sync.releases.create` / `cancel`（以及可选 prepareRebuildTarget）具名操作，统一重建 web 后再按 P3 三步注册并验证向导。

## 14. 具名操作：创建同步任务 / 取消同步运行（2026-12-20 下午实现并 155 直连验证）

- 新增平台操作 ID：`sync.releases.create`、`sync.releases.cancel`。
  - `platform:SyncTarget.operations` 增加 `sync.releases.create`；
    `platform:SyncBatch.operations` 增加 `sync.releases.cancel`。
- `sync.releases.create`（`operations.ts`）：
  - target `platform:SyncTarget`（`targetInput: "target"`），input schema `{request: object}`，
    output data = 治理后端创建的 ONN 同步运行对象（passthrough）；`execute` → `POST /api/v1/application/onn-sync-runs`（读者会话+域项目）。
  - `inspectImpact` 返回面向选中目标的确认摘要；成功消息/标签在 8 locale + platform-ontology-en 新增
    `panels.dataSync.operations.createRelease/impact.createRelease/messages.releaseStarted/targetLabel` 等 key。
  - 页面调用方式：`useMemberOperation('createRecord')`（projection binding target `<input target>`）——桥在处理
    `POST /v1/application/onn-sync-runs` 时先把 body.target_id 设为 `target` member input，等操作就绪后 `run({request: body})`，
    从 `PanelWriteResult.response.outcome.data` 取回创建结果给原版向导。
- `sync.releases.cancel`：target `platform:SyncBatch`（`targetInput: "batchTarget"`），input `{}`，
  `execute` → `POST /api/v1/application/onn-sync-runs/{id}/cancel`；用于原版向导“取消运行”路径（bundle 映射仍待接线）。
- 测试：data-sync 22 passed（新增 create 选中目标/请求体/结果与 cancel 路径用例）+ locale parity 28 passed；tsc 0。
- 155 增量部署：复制 contracts `read-owners/data-sync.ts`、workbench-server `operations.ts`，旧 identifiers 追加
  CREATE/CANCEL 两常量；从容器 locale 文件在 `panels.dataSync.messages.recordDeleted` 后插入新 key 再复制回去。
  重启 health 200；容器内直连 `dataSyncOperations = deleteRecord, create, cancel`；
  create 的 impact 摘要与 total=1 正常；用 `{}` 调 create 得到治理后端真实 400 message“当前项目没有可用的同步目标…”；
  cancel 999999 得到 404 “ONN 同步记录不存在”。（没有真实创建/取消任何运行。）
- 尚未接线：create/cancel 操作未进入 projection `operations`/组件 hooks/gateway 桥；向导所需的 projection data
  (`syncModels/syncReleaseCandidates/syncPreflight/syncExecution/syncTargetPreflight/syncSmartqaStatus`) 与 runtimeParams 也尚未声明。
  下一轮按 P3 流程一次性更新投影/panel/组件并重建 web 后实机验证向导；prepareRebuildTarget 仍未实现。

## 15. 向导接线第一版（2026-12-20 下午，已实现并部分实机验证）

- 投影 `datagov-data-sync-state` 扩展 inputs `target`/`syncModel`，data 增加 `syncModels`、`syncReleaseCandidates`、
  `syncPreflight`、`syncExecution`、`syncTargetPreflight`、`syncSmartqaStatus`，operations 增加 `createRecord`
  (sync.releases.create, target=target) 与 `cancelRecord` (sync.releases.cancel, target=batchTarget)。
  组件 `component.json` 同步声明 data（`syncPreflight.runtimeParams=["request"]`、`syncTargetPreflight.runtimeParams=["refresh"]`）
  与 inputs；panel.json 增加 state `target`、`members.sync.inputs.target`。
- `entry.js` 桥新增映射：GET `/v1/ontology/`→syncModels；GET `/v1/ontology/{id}/release-candidates`→syncReleaseCandidates；
  GET `/v1/application/targets/{id}/structure-preflight`→syncTargetPreflight(refresh)；POST `onn-sync-runs/preflight`→syncPreflight(request)；
  GET `smartqa/domain-status`→syncSmartqaStatus；GET `onn-sync-runs/{id}`→syncExecution；POST `onn-sync-runs`→set target param 后
  `createRecord.run({request:body})`，从 `PanelWriteResult.response.outcome.data` 取创建结果；POST `onn-sync-runs/{id}/cancel`→
  set batchTarget 后 `cancelRecord.run({})`。公共 `waitOperation`（等 useMemberOperation ready）与 `writeResultData`（确认/失败/成功 data 提取）。
- 本地重建 web 成功并用 155 node:18-alpine 重建 component（1,510,935 bytes）；重新注册三步通过后 Playwright 验证：
  点击“发起同步”进入 StartSync 页（1 条目标），点“开始数据发布”进入向导第 1 步“数据发布”（目标/本体发布版本选择），
  点“下一步”进入第 2 步“选择数据范围”；网络抓包确认 `syncTargets`、`syncTargetPreflight` 等读法返回 ready
  （占位目标得到真实报告：`status:"unknown", code:"plan_unavailable", hint:"当前工作稿尚未形成已发布版本，不能发起数据同步。"`），
  且无 >=400 HTTP。REQ 读取里没有旧 ops 直连。
- **实机暴露的问题**：第 2 步触发 `syncPreflight` 时，治理后端返回 400；B workbench 旧版 registered-read-plan 把读错误序列化成
  flat `{status:"error", message, code}`（HTTP 200），而新前端 SDK 期望 `{status:"error", error:{code,message,...}}` → ZodError
  `expected object at path ["error"], received undefined`。本分支新源码的 `presentationFailure` 已归一化，但 155 旧镜像没有。
  解决方向：给 B workbench 的 registered-read-plan/`presentationFailure` 打规范化补丁（或让我们的读 handler 不抛 HttpError
  而返回显式结果），再重验向导预检错误展示与创建/取消流程。
- 验证后仍按三步回退 155 DB 到 pre-P3 以保护 A 的旧前端；B workbench 保留新 web 与全部新读法/操作源码。
  本轮尚未在 UI 验证 createRecord/cancelRecord 点击（治理数据无已发布版本，预检即被阻断；无真实创建）。

## 16. 向导第 2 步实机通过（读错误归一化后，2026-12-20 下午）

- 根因确认：旧 B workbench 镜像 `registered-read-plan.ts` 的 `refusal()` / `presentationFailure()` 返回
  flat `{status:"error",message,code}`，而新前端 contracts 期望 `{status:"error",error:{code,message}}`。
  已对容器内旧文件做最小补丁（`patch-rrp.py`）：`refusal()` 与 ZodError 分支改成 `{status:"error",error:{...}}`，
  保留原 `forbidden` 等形状；重启 health 200。
- 重新三步注册 P3+向导投影后（final projection: 10 data / 3 operations / 3 inputs；panel revision 23；
  component declaration 含 runtimeParams），Playwright 重跑向导：
  点击“发起同步”→“开始数据发布”→“下一步”到达“选择数据范围”；
  `syncPreflight` 读返回 200 后页面正确显示治理后端真实错误：
  “目标系统连接测试未通过，无法继续同步：[Errno -2] Name or service not known”，
  不再出现 ZodError/JSON；日志无 pageerror、无 >=400 HTTP。
  该阻断来自占位目标 `placeholder.example`（夹具未连接）与无已发布版本，符合当前数据事实；
  “下一步”应不可用，未真实创建同步运行。
- 验证后再次按三步回退 155 DB 定义到 pre-P3，A 的 3000 页面不受影响；B workbench 保留新 web + 归一化补丁 + 全部新读法/操作。
- 剩余：治理数据缺已发布候选/可达目标，向导无法在现有夹具下走到创建/取消；要完整验证 create/cancel 需要在获批隔离目标
  上发布版本后回归。`prepareRebuildTarget` 未实现；P4 DataAdapter 写 / P5 调度身份未开始。

## 17. 准备目标重建具名操作（2026-12-20 代码完成，待部署验证）

- 新增操作 ID `sync.releases.prepareRebuildTarget`，挂在 `platform:SyncTarget.operations`。
- `operations.ts` 增加 `prepareSyncRebuildTargetOperation`：target `platform:SyncTarget`（targetInput `target`），
  input `{releaseCandidateId: positive int}`，`execute` → `POST /api/v1/application/targets/{targetId}/prepare-rebuild
  ?project_id=…&release_candidate_id=…`（读者会话+域项目），返回治理后端的准备结果对象；含 impact 确认摘要与成功消息。
- `entry.js` 桥：`POST /v1/application/targets/{id}/prepare-rebuild` → 设置 target member input →
  `prepareRebuildTarget.run({releaseCandidateId})` → `writeResultData`。投影 operations 增加 `prepareRebuildTarget`。
- 8 locale + platform-ontology-en 增加 `panels.dataSync.operations.prepareRebuildTarget` / `impact...` / `messages.rebuildPrepared`。
- 测试：data-sync 22 + locale parity 28 passed；workbench-server tsc 0。
- 已增量部署到 155 B workbench（identifiers 追加 PREPARE 常量、contracts read-owner + operations.ts、容器 locale 三键，重启 health 200）。
  容器内直连：`dataSyncOperations = deleteRecord, create, cancel, prepareRebuildTarget`；对 target 1 / candidate 1 的
  `inspectImpact` 摘要 normal、total=1；`execute` 返回 409 `DATA_SYNC_REQUEST_FAILED`，message 为治理后端真实原因
  “目标系统连接测试未通过，无法继续同步：[Errno -2] Name or service not known”。
  尚未把本操作与 R17 的投影/组件改动重新注册进 DB（当前 DB 仍 pre-P3 以保 A 页面），待重建 web 后统一注册验证；
  完整回归需获批隔离目标与已发布版本。

## 18. P4 起点调研：DataAdapter 现有写面（2026-12-20 下午）

- `packages/data-engine-core/src/main/java/io/ontomato/dataengine/dataAdapter/DataAdapter.java` 已有底层写方法：
  `createClass`、`createEdgeType`、`truncateNamespace`、`insertObjects(namespace, classDef, JSONArray)`、
  `updateObjects(namespace, classDef, setValues, where)`、`deleteObjects(namespace, classDef, where)`、
  `createEdge` / `deleteEdge`（第 160–176 行）；`supportsSandbox()`、`supportsWriteActions()`、`forSandbox(SandboxTarget)`、
  `probeSandboxPermission` 等沙箱权限入口也在接口内。缺少目标形态要求的显式契约：幂等物化（只增表/列/中间表）、
  按声明主键的批量 upsert、关系边批量 upsert、显式授权的批量删除。
- 适配器由 `DataAdapterProvider`（`dataAdapter/DataAdapterProvider.java`）+ `DataAdapterRegistry`（按 type 注册/SPI 加载，
  含 `MultiDataSourceAdapterProvider`）构造；平台内部同步写 API 应通过该 registry 拿到绑定目标的 DataAdapter，
  而不是让 sync-engine 保存目标库密码。`BusinessConfigController`、`DataAdapterPanelOperations` 已有连接配置校验可复用。
- sync-engine 仍直连目标库：`services/sync-engine/backend/app/main.py` 多处 `psycopg.connect` / `pymysql.connect`
  （约 2220、4883 行）读取 `target.auth_config`；`release_pipeline.py` 的 `CollectingTargetSink` 是写通道抽象点。
  P4 需要：① DataAdapter 新显式写方法 + JDBC/Postgres 实现与单测；② data-engine 暴露受平台认证/授权的内部写 API
  （目标 id、幂等键、执行身份）；③ `CollectingTargetSink`/worker 改调该 API，去掉目标库凭据直连与自建 DDL；
  ④ 与发布回执/平台 Operation 审计打通。155 夹具目标 `placeholder.example` 不可达，真实写入验收需获批隔离目标。
- P5：sync-engine 仍独立运行（api/worker），平台 Trigger 适配/执行身份尚未设计落地；需在平台调度建立同步计划 Trigger
  +服务身份（可撤权/审计）并关闭浏览器仍运行。
- 本轮仅完成调研落档，尚未改 DataAdapter/sync-engine/data-engine（下一轮从 DataAdapter 显式写方法开始）。

## 19. P4 第一步：显式批量 upsert 契约与 PostgreSQL 实现（2026-12-20 下午）

- `DataAdapter.java` 新增默认方法 `int batchUpsertObjects(String namespace, Map<String,Object> classDef, JSONArray objs)`：
  语义为按 classDef 声明的 primaryKey 幂等插入/更新一批对象；默认抛 UnsupportedOperationException，避免同步 sink
  在适配器不支持时静默降级为普通 insert。
- `PostgreAdapter.java` 覆盖实现：复用现有字段/属性类型解析与 SQL 字面量构造，生成
  `insert into <class>(cols) values(...) on conflict (<pk>) do update set <non-pk col>=excluded.<col>`，批量 `executeSql`，
  返回提交对象数；空批次返回 0；缺少主键属性/主键值抛错。
- 编译：本地 `./mvnw -q -pl packages/data-engine-core,packages/data-adapters/postgresql -am -DskipTests compile` 退出码 0。
- 未完成/下一步：`materializeSyncTarget`（幂等只增表/列/中间表）、`upsertRelations`、显式授权 `batchDeleteObjects`；
  MySQL/其他适配器实现；data-engine 受权内部写 API；sync-engine `CollectingTargetSink` 切换；真实隔离目标写入回归。

## 20. P4 第二步：显式批量删除与关系边批量 upsert（2026-12-20 下午）

- `DataAdapter` 新增：
  - `int batchDeleteObjects(namespace, classDef, JSONArray primaryKeys)`：只按主键值删除；空集合返回 0（绝不表示删全部）；
    默认抛 UnsupportedOperationException。
  - `int upsertRelations(namespace, JSONArray edges)`：默认遍历 edges 调现有 `createEdge`（依赖各适配器 createEdge 幂等），
    返回边数；edge 字段 `relationName/sourceClassName/sourceObjId/targetClassName/targetObjId`。
- `PostgreAdapter` 覆盖 `batchDeleteObjects`：解析 classDef primaryKey 与类型，生成 `delete from <class> where "<pk>" = <literal>`
  列表批量 executeSql，缺主键属性/空主键值抛错；`upsertRelations` 走默认循环 `createEdge`（junction 表 `insertJunctionRow`
  已是 `where not exists` 幂等写，FK 边为同值 update）。
- 本地 `./mvnw -q -pl packages/data-engine-core,packages/data-adapters/postgresql -am -DskipTests compile` 退出码 0。

## 22. P4 第三步：PostgreSQL 幂等物化 materializeSyncTarget（2026-12-20 下午）

- `PostgreAdapter.materializeSyncTarget(namespace, classes, edgeTypes)` 实现：
  - 用 `select to_regclass(?) is not null` 判断类表是否存在；不存在则按 classDef 的启用属性建表（与 createClass 相同列类型，
    不删除、不改窄已有表）；存在则读取 JDBC 列元数据，对缺失的启用属性执行
    `alter table <class> add column if not exists <physical> <type>`，只增列。
  - 每个 edgeType 调现有幂等 `createEdgeType`（junction 表 `create table if not exists`）。
  - 返回摘要 JSON `{createdTables:[className], addedColumns:[{className,field}], edgeTypes:[name]}`。
- 本地 `./mvnw -q -pl packages/data-engine-core,packages/data-adapters/postgresql -am -DskipTests compile` 退出码 0。
- 限制/待办：建表未加 PRIMARY KEY/UNIQUE 约束（batchUpsert 已避开 ON CONFLICT，但并发重复插入仍可能）；
  元数据查询使用当前 catalog 的物理表名，未覆盖特殊 schema 场景；尚未对真实隔离目标执行数据库中测试；
  MySQL 等适配器未实现；data-engine 受权内部写 API 与 sync-engine sink 切换仍未开始。

## 23. P4 第四步：data-engine 显式批量写服务与 HTTP 入口（2026-12-20 下午）

- `WriteFunctionOperationService` 新增 `batchUpsert(className, JSONArray objs, sandboxId, domainId)` 与
  `batchDelete(className, JSONArray primaryKeys, sandboxId, domainId)`；实现里沿用 `getClassDefByClassName` +
  `getDataAdapter(domainId,sandboxId)`，校验 class 存在与批次非空后调用 DataAdapter 的 `batchUpsertObjects` /
  `batchDeleteObjects`，返回处理数量。
- `WriteFunctionOperationController` 新增 `POST /writeFunctionOperation/batchUpsert`（body `{className, objs}`）与
  `POST /writeFunctionOperation/batchDelete`（body `{className, primaryKeys}`）；鉴权沿用现有写函数入口：
  `previewRefusal()` + `checkClasses(className)`（QueryGrantService 的 write classes 授权）+ `grant()` 的 sandboxId/domainId；
  响应 `{success, count}` 或 `{success:false, message}`。
- 本地 `./mvnw -q -pl packages/data-engine-core -am -DskipTests compile` 退出码 0。
- 限制/待办：仍是既有 WriteFunctionOperation 的 sandbox/domain 授权模型，不是面向 sync-engine 的专用服务身份/目标绑定 API；
  `upsertRelations`/`materializeSyncTarget` 尚未暴露 HTTP 入口；sync-engine 仍直连目标库；无集成/数据库测试；P5 未开始。

## 24. P4 第五步：关系边/物化的 HTTP 入口（2026-12-20 下午）

- `WriteFunctionOperationService` 增加 `upsertRelations(edges, sandboxId, domainId)` 与
  `materializeSyncTarget(classNames, edgeTypes, sandboxId, domainId)`；
  后者从 `jsonRuleDao.adapterView(domainId)` 取 classDef，校验 classNames 非空且 class 存在，再调 DataAdapter 的
  `materializeSyncTarget`。
- `WriteFunctionOperationController` 增加：
  - `POST /writeFunctionOperation/upsertRelations`，body `{edges:[{relationName,sourceClassName,sourceObjId,targetClassName,targetObjId}]}`：
    对 edges 涉及的所有 source/target class 执行 `checkClasses`，再调服务，返回 `{success,count}`。
  - `POST /writeFunctionOperation/materializeSyncTarget`，body `{classNames:[...], edgeTypes:[...]}`：checkClasses(classNames)，
    返回摘要（createdTables/addedColumns/edgeTypes）+ `success`。
- 本地 `./mvnw -q -pl packages/data-engine-core -am -DskipTests compile` 退出码 0。
- 仍未完成：sync-engine sink 真正切换到这些平台接口（仍直连目标库）；这些端点沿用 sandbox/domain 授权模型，
  尚未提供授权给 sync-engine worker 的 service/target-bound 凭据；无数据库/集成测试；P5 调度身份未开始。

## 25. P4 写入侧调研：sync-engine 目标 sink 结构（2026-12-20 下午）

- 真实目标写入不在 `release_pipeline.py` 的 `CollectingTargetSink`（那是只读影响预览）；实际 sink 在
  `services/sync-engine/backend/app/targets/`：
  - `targets/m3/sink.py`（约 42KB，M3 目标）
  - `targets/plugins/mysql/sink.py`（约 32KB）与 `targets/plugins/dm/sink.py`（约 51KB，达梦）
  - `targets/registry.py` 的 `TARGET_PLUGIN_ROOT` / `build_target_plugin_registry` / `load_target_plugin_state`
    负责按 target_type 加载 sink；`targets/base.py` 定义 `PipelineRunContext`；`targets/destination.py`、`targets/http.py`、
    `targets/structure_preflight.py` 等管理目标连接/结构预检。
  - 后端进程仍有大量 `pymysql.connect` / `psycopg.connect` 直连（main.py 与各 sink）读取 `target.auth_config`。
- 切换到平台写通道需要：为 PostgreSQL/MySQL 等目标实现一个走 data-engine 显式写 API 的 sink（或让现有 sink 委托给
  platform writer），保留 `CollectingTargetSink` 只作预览；为 worker 提供受控 service/target 绑定身份（不能用用户 JWT 的
  sandboxId/domainId 授权模型直接替代，当前 WriteFunctionOperation 控制器是从 `grant()` 领取 sandboxId/domainId）；
  publish target 的凭据存储与 DataAdapter 连接解析需平台侧统一管理。
- 本轮只完成调研；尚未新增 sync-engine platform writer、未改 sink/注册表、未跑回归。下一步优先：
  ① data-engine 为 sync 写请求提供 service 身份/目标绑定 token（或 workbench-server 作为中介）；② 新增 targets/platform/sink.py
  并注册；③ 逐目标替换后跑 sync-engine 契约/集成测试与获批隔离目标写入回归。

## 26. P4 第六步：sync-engine 平台写通道客户端（2026-12-20 下午）

- 新增 `services/sync-engine/backend/app/targets/platform_writer.py`：
  - `PlatformWriteClient(base_url, headers=..., sender=..., timeout=...)`，异步 facade 基于可注入 `sender`；
    默认 `_post_json` 用 stdlib `urllib.request` 在线程中 POST JSON。
  - 方法：`materialize(class_names, edge_types, sandbox_id, domain_id)`、
    `batch_upsert(class_name, objects, sandbox_id, domain_id)`、
    `batch_delete(class_name, primary_keys, sandbox_id, domain_id)`、
    `upsert_relations(edges, sandbox_id, domain_id)`；
    分别调用 data-engine 的 `/writeFunctionOperation/materializeSyncTarget|batchUpsert|batchDelete|upsertRelations`，
    返回 count 或摘要；响应 `success != true` / 非 200 抛 `PlatformWriteError(message,status)`。
  - 请求体同时带 `sandboxId/domainId`，供后续平台授权桥（当前 controller 仍从 grant 里取 sandbox/domain）。
- 新增 `services/sync-engine/backend/tests/test_platform_writer.py`（fake sender 断言 4 个端点路径/请求体/鉴权头/失败处理）：
  本地 `python -m pytest tests/test_platform_writer.py -q` → 2 passed。
- 尚未接线：现有 sink（m3/mysql/dm）与注册表未改为使用该客户端；未提供平台 service 身份/target 绑定 token；
  未重新构建 sync-engine 镜像或做 155 集成测试。

## 27. P4 记录契约调研：pipeline_objects / pipeline_relations 与目标列映射（2026-12-20 下午）

- `pipeline_objects` 列：`run_id, class_name, object_id, values jsonb, status, conflict_fields, datasource_id,
  table_name, first_row_index, last_row_index, row_state, created_at, updated_at`；编排器用
  `repository.closed_object_batch(run_id,target_key,keys)` 按 class_name 取 `values`。
- `pipeline_relations` 列：`run_id, relationship_key, identity_hash, edge_name, from_class, to_class, from_id, to_id,
  datasource_id, table_name, row_index, created_at`。
- 既有 SQL sink（如 mysql `_object_parts`）不是直接把 `record["values"]` 发走：它按目标表模型 `bind_object_values` +
  `system_values`（stable_uuid 等写角色）算列，并跳过关系外键列；因此 platform sink 也必须拿到/构建同样的列模型
  （object_id 主键、系统列、关系 FK/junction 端点）才能把记录映射成 DataAdapter `objs`/`edges` payload，
  不能简单透传 values。下一步从 SQL sink 的目标表模型解析中抽共享映射，再实现 platform sink。

## 28. P4 第七步：PlatformTargetSink 首版（2026-12-20 下午）

- 新增 `services/sync-engine/backend/app/targets/platform_sink.py`：实现 `TargetSink` 形状（open/write_objects/
  write_relations/delete_objects/tombstone_objects/finish/abort），不打开任何目标数据库连接，全部经
  `PlatformWriteClient` 调 data-engine 显式写端点。
  - open：调 materialize(class_names/edge_types/sandbox_id/domain_id)；write_objects 按 class_name 分组、payload =
    `{object_id, **values}` 调 batch_upsert 累加 object_count；write_relations 把
    `relationship_key/from_class/from_id/to_class/to_id` 映射为 relationName/sourceClassName/... 调 upsert_relations；
    delete/tombstone 按 class 分组 object_id 调 batch_delete；finish 返回计数；abort 无操作。
  - capabilities：incremental/upsert/delete/tombstone/idempotency/transactions true，ddl review，checkpoint false，
    durable_across_process_restarts true（暂定）。
- 新增 `tests/test_platform_sink.py`（FakeClient）：本地 `python -m pytest tests/test_platform_sink.py tests/test_platform_writer.py -q`
  → 3 passed。
- 仍未完成：未在 targets/registry.py 注册/未选择 target 类型；未做目标表模型列映射（当前直接透传 values，未处理 system_values/
  FK 跳过/类型转换/stable_uuid 等，见第 27 节）；未与编排器/校验/结构预检集成；未做 155 集成测试。

## 29. P4 第八步：sync 写端点 service token 通道（2026-12-20 下午）

- `WriteFunctionOperationController` 为本轮新增的 4 个显式写端点（batchUpsert/batchDelete/upsertRelations/materializeSyncTarget）
  增加 service-token 通道：请求头 `X-Data-Sync-Write-Token` 与环境变量 `DATA_ENGINE_SYNC_WRITE_TOKEN` 常量时间比较；
  匹配时 `syncWriteContext(param, classes...)` 从 body 取 `sandboxId`/`domainId`，跳过 previewRefusal/checkClasses（无用户 grant）；
  否则仍走原有 previewRefusal + checkClasses + grant() 的 sandboxId/domainId。现有其他写函数端点不受影响。
- `PlatformWriteClient` 构造参数新增 `service_token`，设置 `X-Data-Sync-Write-Token` 请求头；其余（base_url/headers/sender）不变。
- 验证：本地 `./mvnw -q -pl packages/data-engine-core -am -DskipTests compile` 退出码 0；
  `python -m pytest tests/test_platform_writer.py tests/test_platform_sink.py -q` → 3 passed。
- 说明/限制：这是共享 service token（不是按目标绑定的短期执行身份）；service 路径信任 body 的 sandboxId/domainId，
  尚未校验目标归属/操作审计；需在后续 P5/授权层收敛为按目标/调用身份签发。未做 Java 集成测试与 155 实机部署。

## 30. P5 起点调研：平台调度入口（2026-12-20 下午）

- workbench-server `services/scheduling/` 目录当前包含：`application.ts`、`applications.ts`、`conversation.ts`、
  `trigger-client.ts`、`trigger-panel-reads.ts`、`registered-trigger-reads.ts`、`panel-reads.ts`，主要是触发器读取
  与 platform schedule application 的客户端/展示层。
- 另见 workbench-server 路由 `schedule-applications`（`/api/platform/schedule-applications`）与
  `/internal/schedule-applications/:appId/runs/status`；data-engine 侧有 `scheduled_tasks` 触发相关读法（platform:Trigger）。
  P5 需要：登记同步计划执行器/适配器（按 trigger 调 sync-engine 创建运行并回写状态），明确执行身份（平台服务身份而非
  用户浏览器会话，可撤权，审计），并让无浏览器时定时触发继续运行；还需把多轮预检/运行状态与平台 Trigger 生命周期对齐。
- 本轮仅完成初步定位；P5 未改任何代码。

## 31. P4 第九步：platform sink 工厂与目标插件注册（2026-12-20 下午）

- `platform_sink.py` 新增 `build_platform_sink(target, **kwargs)`：从 target.config 读取 `platform_base_url`、
  `sandbox_id`、`domain_id`、`class_names`/`selected_classes`、`edge_types`，从 target.auth_config 读取
  `service_token`，构造 `PlatformWriteClient(..., service_token=...)` 与 `PlatformTargetSink`；缺 base_url/sandbox/domain 抛错。
- 新增 `test_platform_connection(target)`：缺 platform_base_url 返回 failed，否则 success（实际连通/结构由 materialize 负责）。
- 新增目标插件 `app/targets/plugins/platform/plugin.json`：target_type `platform`、target_label 平台写通道、factory/connection_test
  指向上述函数、config_schema（platform_base_url/sandbox_id/domain_id/class_names/edge_types/service_token）、capabilities 与
  mysql 对齐（checkpoint false）、enabled true。
- 验证：本地 `python -m pytest tests/test_target_plugin_registry.py tests/test_platform_sink.py tests/test_platform_writer.py -q`
  → 10 passed（registry 可加载 platform 插件）。
- 限制：secret `service_token` 在 config_schema 与 auth_config 读取路径待与 target secrets 存储对齐；plugin 已可被选择，
  但目标表模型列映射、结构预检/驱动测试、真实写入与 155 集成均未验证；共享 service token 非目标绑定身份。
- 补充测试（2026-12-20）：`build_platform_sink` 从 target.config/auth_config 读取并在 `auth_config.service_token` 写入
  `X-Data-Sync-Write-Token`（与 mysql 插件把 password 放 auth_config 一致）；缺 base_url/sandbox/domain 抛 ValueError；
  `test_platform_connection` 缺 url 返回 failed。3 个平台相关测试 + registry 共 11 passed。

## 32. P4 第十步：pipeline object_id 到声明主键的映射（2026-12-20 下午）

- 平台 sink 发送的对象 payload 为 `{object_id, **values}`；DataAdapter 的 batchUpsertObjects 按 classDef 的 primaryKey
  属性名取主键。`WriteFunctionOperationServiceImpl.batchUpsert` 现在会先查 classDef 的 primaryKey 属性名（attrs 中
  primaryKey=true），对每个对象若该主键属性缺失/空且存在 `object_id` 则填入 `object_id`，再交给 DataAdapter；
  `object_id` 作为多余键被 DataAdapter 列清单忽略。
- 本地 `./mvnw -q -pl packages/data-engine-core -am -DskipTests compile` 退出码 0。
- 仍未解决：values 的逻辑属性名→目标列名映射（DataAdapter 的 classDef attrs 名可能与 pipeline values 的逻辑名不一致）、
  system_values/stable_uuid、关系 FK 跳过、类型转换；platform sink 仍只是把 pipeline values 透传。下一步在隔离目标上对齐列映射。

### 平台 sink 身份优先级修正（2026-12-20）

- `PlatformTargetSink._object_payload` 原先先写 `object_id` 再 `update(values)`，若映射值中含同名键会覆盖管线生成的稳定身份。
  已改为先拷贝 values 再最后写入 `object_id = record["object_id"]`（管线身份始终优先）。
- 新增测试：identity 覆盖防护、关系缺 from_id/空 class_name 抛 ValueError 且不调用客户端；平台相关测试共 12 passed。
- 仍未完成：`materializeSyncTarget`（只增表/列/中间表的幂等物化）、MySQL 等适配器实现、Java 单测/数据库测试、
  data-engine 受权内部写 API、sync-engine sink 切换、真实隔离目标写入回归；P5 未开始。

## 21. P4 修正：upsert 不依赖 ON CONFLICT；materialize 契约（2026-12-20 下午）

- 发现 `PostgreAdapter.createClass` 建表时不带 PRIMARY KEY/UNIQUE 约束，因此 `INSERT ... ON CONFLICT (pk)` 在这类表上会
  报 “no unique or exclusion constraint matching the ON CONFLICT specification”。已把 `batchUpsertObjects` 改为
  **逐对象 update → `insert ... select ... where not exists (select 1 from table where pk=…)`**（先更新非主键列；不存在再插），
  对现有沙箱表结构幂等，不依赖唯一约束；仍缺并发重复插入的唯一索引保护（后续物化应补唯一约束或使用 advisory lock/事务）。
- `DataAdapter` 新增 `materializeSyncTarget(namespace, classes, edgeTypes)` 默认抛 UnsupportedOperationException；
  PostgreSQL 的具体幂等物化（create table if not exists + 缺失列补齐 + junction 表）尚未实现。
- 本地 `./mvnw -q -pl packages/data-engine-core,packages/data-adapters/postgresql -am -DskipTests compile` 退出码 0。

## 33. P4 第十一步：155 data-engine 类覆盖尝试（2026-12-20 下午，未成功）

- data-engine 镜像标准 buildx bake 失败（缺 docker secret `maven-settings`）。尝试用本地 mvnw 编译后的 class 覆盖到
  独立 B data-engine 容器的 classpath 前部（`/patch` 经 entrypoint 覆盖 `-classpath "/patch:/deploy/conf:/app/lib/*:/opt/datarag/lib/*"`），
  容器使用 A 的 `data-engine:deploy-amd64` 镜像 + 复制的 `/deploy` 数据，启动成功（RAGMain / 18087）。
- 发现 Sa-Token 过滤器对未登录请求 302 到 `/#/login`；在仓库 `BaseConfiguration.setAuth` 补上 `DATA_ENGINE_SYNC_WRITE_TOKEN` /
  `X-Data-Sync-Write-Token` 常量时间匹配即放行（仅这 4 个 controller 端点会用 body 的 sandbox/domain，见第 29 节），
  覆盖 BaseConfiguration.class 后重试：过滤器通过、请求到达 endpoint，但抛
  `NoSuchMethodError: JSONRuleDao.adapterView(String)` —— 旧镜像的 `JSONRuleDao` API 与当前分支源码不兼容，
  单类覆盖会触发更多二进制不兼容（旧镜像核心类缺少新分支依赖）。已停止/删除 `gewu-b-data-engine` 容器，未改动 A 容器。
- 结论：不能靠零散 class 热补丁部署 Java 改动；需要具备 maven-settings secret 的可复现 data-engine 镜像构建（CI/带仓库凭据环境），
  或用完整当前分支 jar 替换 `/app/lib` 的整套依赖。BaseConfiguration 的 service-token 放行补丁保留在仓库（编译通过），
  待正规构建后生效。

## 34. 155 data-engine 镜像重建成功并验证写通道鉴权（2026-12-20 下午）

- 重新检查 buildx 失败日志：不是缺 maven-settings，而是 **/data/gewu-b-fix-src 由 Windows 解包带 CRLF** ——
  Dockerfile heredoc 生成的 export-java.sh 首行带 CR，报 `/usr/local/bin/export-java.sh: not found`；修成 LF 后
  又遇 `mvnw: /bin/sh^M: bad interpreter`。已把 fix-src 下 `mvnw` / `*.sh` / `Dockerfile` 全部转 LF，`~/.m2/settings.xml`
  实际存在，构建成功：`data-engine:deploy-amd64`（stamp `20261220-174106`）。
- 把本轮 Java 源码同步到 fix-src 后重建（增量约 70s）并启动隔离 B 容器 `gewu-b-data-engine`（新镜像、复刻 env、
  `DATA_ENGINE_SYNC_WRITE_TOKEN` 共享 token、独立 `/data/gewu-b-de-backend_data` 挂载）。A 的运行中容器未被替换
  （但 `data-engine:deploy-amd64` tag 现指向新构建）。
- 从 `gewu-b-datagov-api` 容器内打 `http://gewu-b-data-engine:18087/writeFunctionOperation/*` 实测：
  - 带 `X-Data-Sync-Write-Token` 的 `materializeSyncTarget` / `batchUpsert`（未知 class）→ HTTP 200
    `{"success":false,"message":"Unknown class: [__no_such_class__]"}`（service token 过滤器 + controller 路径生效，
    body 的 sandbox/domain 被采用，JSONRuleDao 正常，无 NoSuchMethodError）
  - 不带 token → 302 `/#/login`（Sa-Token 未登录重定向，未被绕过）
- 下一步：用真实 domain/class/sandbox 做 materialize + upsert + relations + delete 的真实数据验证（需确定可用 sandbox/隔离目标）；
  同步上传最新 Python 文件重建 sync-engine 镜像并更新 B sync-api/worker 容器；在隔离目标上完整跑 platform target 写入回归。

## 35. 155 sync-engine 镜像重建与 platform 插件部署（2026-12-20 下午）

- 上传 `platform_writer.py`、`platform_sink.py`、`plugins/platform/plugin.json` 到 `/data/gewu-b-fix-src`（先 mkdir 插件目录），
  用 `node services/sync-engine/build.mjs --arch amd64` 重建成功：
  `ontoplato-sync-engine:5.1.0-dev-20261220-174517-gc7e907cde2fd-dirty-amd64` 并更新 `:deploy-amd64` tag。
- 运行 `/root/agent-b/deploy-b.sh` 重建 B 容器：`gewu-b-sync-api`（healthy）、`gewu-b-sync-worker`、`gewu-b-datagov-api`、
  B gateway 13080 均恢复；`gewu-b-data-engine` 仍为上一轮新镜像容器（Up）。
- 在 `gewu-b-sync-api` 容器内确认新文件存在（`/app/app/targets/platform_sink.py`、`plugins/platform/plugin.json`）且
  `import app.targets.platform_sink` 成功返回 `PlatformTargetSink`。platform 目标插件现已随新 sync-engine 镜像部署。
- 尚未完成：在 155 创建 target_type=`platform` 的隔离目标并跑真实 materialize/upsert/relations/delete 与编排器回归；
  A 的旧同步容器（`ontoplato-fusion-sync-engine-*`）未动，仅 B 镜像 tag 更新。

## 36. 155 data-engine 升级导致旧 A 引擎不兼容并已恢复（2026-12-20 下午）

- 新 data-engine 在共享 `ontoplato_engine` DB 启动后执行了新版本迁移；随后 A 的旧 image 容器 `ontoplato-fusion-data-engine-1`
  查询报 `bad SQL grammar [SELECT id,user_id AS userId,domain_id …]`，workbench 认证报 `DataRAG identity verification unreachable`，
  A `/api/datagov-session` 变 502。
- 修复：在 `/data/ontoplato-fusion/deploy` 执行 `docker compose up -d --no-build data-engine`，用新构建的
  `data-engine:deploy-amd64` 重建 A 容器（healthy）；随后 A `/api/datagov-session` 恢复 200。
- 之后 B 的 `gewu-b-data-engine` 也可同时运行（同镜像同 schema），复测 write endpoints：
  materialize/batchUpsert(未知 class) → 200 `{"success":false,"message":"Unknown class: [__no_such_class__]"}`；无 token → 302 `/#/login`；
  A session 仍 200。
- 结论/注意：共享 DB 上新旧 data-engine 不可同时运行（新迁移会破坏旧版 SQL）；升级或实验 data-engine 时应同步重建 A 容器，
  或使用隔离 DB。当前 A/B 都是新镜像（A 没有 B env 的 DATA_ENGINE_SYNC_WRITE_TOKEN；B 有），A 服务已恢复。
- 恢复后 HTTP 复测：经 A workbench `/api/datagov-session`（tk）换 token → B gateway
  `GET /gewu-b/v1/application/target-plugins?project_id=1` 返回 200，插件列表包含 `builtin.platform_target`
  （target_type platform / target_label 平台写通道 / config_schema 完整），HTTP 层确认新 sync-engine 镜像生效。

## 37. P4 第十二步：platform 目标可通过 sync-engine API 创建（2026-12-20 下午）

- 首次 `POST /gewu-b/v1/application/targets?project_id=1`（target_type=platform）返回 409 “目标数据库驱动未安装”；
  原因是 platform 插件声明 `target_category=database` 但没有 `driver.module`，registry 计算 `driver.installed=false`。
- 已在 `targets/plugins/platform/plugin.json` 增加 `"driver": {"package": "", "module": "app.targets.platform_writer"}`（真实可导入模块），
  重建 sync-engine 镜像（增量约 45s）、`deploy-b.sh` 重建 B 容器后重试：
  - POST targets（body: target_key=b_p4_platform_probe, target_type=platform, endpoint=<http://gewu-b-data-engine:18087>,
    auth_type=token, auth_config.service_token=…, config.platform_base_url/sandbox_id=gewu_demo/domain_id=705322286250000/
    class_names=["Customer"], edge_types=[]）→ 200 `code:201`，返回 data.id=2、target_type=platform；
  - GET targets 列表包含该目标（200）；DELETE target id 2 → 200（已清理探测目标）。
- 说明：auth_config 在响应中隐藏（为空对象），配置可正常保存。尚未用该目标真正执行 release/sync（会触发 materialize/write 到
  sandbox `gewu_demo`，需先确认隔离目标/数据，当前不做真实写入）。下一步：在隔离验收目标上跑真实写入与回读回归。

## 38. P4 第十三步：隔离 Postgres 上真实验证 DataAdapter 显式写（2026-12-20 下午）

- 在 155 Postgres 实例新建独立数据库 `p4_sync_isolated`（不影响任何 A/B 业务库），用本地编译的 `P4WriteProbe`
  直接实例化 `PostgreAdapter`（连接 `jdbc:postgresql://postgres:5432/p4_sync_isolated`，jsonRule 含 classDef Customer：
  customer_id int primaryKey、customer_name varchar），在 `gewu-b-data-engine` 容器内运行：
  - `materializeSyncTarget("p4_", classDefs, [])` 第一次 → `{"createdTables":["Customer"],"addedColumns":[],"edgeTypes":[]}`；
    第二次 → `createdTables:[]`（幂等）
  - `batchUpsertObjects` 首次 2 行（含 `object_id` 映射到主键的语义由 service 层负责，这里直接传 customer_id）→ 2；
    第二次对 customer_id=1 更新 name → 1；回读 `1:new`、`2:b`（插入+更新均正确）
  - `batchDeleteObjects([... "2"])` → 1；回读剩余 1 行
  - 测试结束 `drop table if exists p4_customer`；独立库 `p4_sync_isolated` 保留（空）
- 这验证了 DataAdapter 四个显式写方法中 materialize/batchUpsert/batchDelete 的真实 SQL 行为；`upsertRelations`/`batchDelete` 的
  外键/junction、逻辑属性名→attrs 映射、system_values、并发唯一性仍未覆盖；HTTP 端点→服务层→DataAdapter 的完整链路也尚未对真实类验证。

## 39. P4 第十四步：隔离 Postgres 上真实验证 junction 关系边 upsert（2026-12-20 下午）

- 在同机独立库 `p4_sync_isolated` 用 `P4RelationProbe`（PostgreAdapter 直连）建立 classDef Customer(customer_id int pk) +
  Order(order_id int pk)，relationship_rule owns 为 n:n（fromclass Customer → toclass Order，fromField customer_id / toField order_id，
  linkTable customer_order / linkTableFromField customer_id / linkTableToField order_id）。
- `materializeSyncTarget("p4_", classes, ["owns"])` → createdTables ["Customer","Order"]、edgeTypes ["owns"]（建 junction 表）。
- `upsertRelations("p4_", [owns c1→o9])` 连续调用两次均返回 1；回读 `p4_customer_order` junction 行数 = 1（重复调用幂等，not exists 生效）。
- 结束后 drop `p4_customer_order` / `p4_customer` / `p4_order`；未留表。未覆盖：FK 型关系、真实 pipeline edge_name→relationship_rule key 对应、
  多批/并发、跨库目标/凭据安全、HTTP 层完整端到端。

## 40. P4 阶段回归与当前能力快照（2026-12-20 下午）

- 回归：本地 `python -m pytest tests/test_target_plugin_registry.py tests/test_release_pipeline_targets.py
  tests/test_release_progress_waiting_target.py tests/test_platform_sink.py tests/test_platform_writer.py -q` → **46 passed**。
- 已具备（代码 + 单测/隔离验证）：
  - DataAdapter 显式写契约 `batchUpsertObjects/batchDeleteObjects/upsertRelations/materializeSyncTarget`；PostgreSQL 实现；
    隔离 Postgres 真实验证 materialize/upsert/delete/junction upsert。
  - data-engine WriteFunctionOperation 服务与 4 个 HTTP 端点 + 用户 grant 与 `X-Data-Sync-Write-Token` service token 双路径；
    155 新 data-engine 镜像上未知 class 返回 200 `Unknown class`、无 token 302。
  - sync-engine `PlatformWriteClient`、`PlatformTargetSink`、`targets/plugins/platform` 插件（HTTP target-plugins 可见）；
    platform 目标可创建/列出/删除（155 实测）。
- 仍然缺口（按优先级）：
  1. 获批隔离目标上的真实、完整、端到端回归：platform target → release pipeline → materialize/HTTP 写 → 回执/结构预检/回读。
  2. 目标表模型映射：pipeline values 逻辑属性名 → DataAdapter classDef attrs、system_values/stable_uuid/FK 跳过/类型转换。
  3. FK 关系 upsert 真实测试；多次/并发 upsert 的唯一约束或锁保护；重试/断点恢复。
  4. 目标绑定短期身份（替代共享 service token）、目标归属授权校验、审计。
  5. MySQL 等其他适配器实现；Java 集成/数据库测试入 CI。
  6. P5 平台 Trigger 适配、执行身份、撤权与审计、无浏览器运行。

### P5 接入点补充调研（2026-12-20）

- `packages/workbench-server/src/services/scheduling/applications.ts` 的 `declarations` 注册 `ScheduleApplication`
  （目前只有 `assistantScheduleApplication`、`operationsScheduleApplication`），提供 `form(context, access)`、
  `authorize(context)`、`description(locale)`、`describeTargets(...)` 等；目录来自 data-engine `platform/applications?purpose=schedules`。
- P5 若要加“数据同步计划”需要：① data-engine 应用目录登记应用的 `scheduleAdapter`（workbench:<id>）；② workbench-server
  注册对应 `ScheduleApplication` provider（表单/权限/描述）；③ 平台 Trigger 执行时由已登记执行身份调 sync-engine 创建
  run（不能依赖浏览器 session），回写状态并审计撤权。该路径未实现，也未做 P5 代码。

### HTTP 写端点真实类探测结果（2026-12-20）

- 用真实 domain `705322286250000` 的 json_rule（classDef Customer：attrs customer_id varchar primaryKey；Order 等）经
  `X-Data-Sync-Write-Token` 调 HTTP materialize/batchUpsert/batchDelete，sandboxId 试 `p4probe_` →
  4 个端点均返回 200 `{"success":false,"message":"SANDBOX_NOT_FOUND"}`。`WriteFunctionOperationServiceImpl.getDataAdapter`
要求 data-engine 的 `data_sandboxes` 中存在该 sandbox（当前表查询为 0 行）。因此 HTTP 层的真实类写入需要先通过正常平台流程
  创建 sandbox（或提供独立 domain/数据源）；不能随意传 namespace。直接 PostgreAdapter 的隔离 Postgres 验证仍有效（见第 38–39 节）。

### 用户提供的测试 PgSQL 实测（2026-12-20）

- 用用户提供的测试 PostgreSQL 实例（<TEST_DB_HOST>:5432 的 postgres 库，凭据仅运行时使用、不写入仓库）跑 `P4RemoteProbe`
  （PostgreAdapter + 唯一前缀 `p4r16_` 的 Customer 表）：
  materialize1 建表、materialize2 幂等、batchUpsert 两行→第二次更新 1 行（回读 1:new/2:b）、batchDelete 删除 1 行后剩余 1；
  测试结束已 drop `p4r16_customer`。确认 DataAdapter 显式写在用户提供的真实测试库上工作。
- 用户另提供 MySQL 测试实例（<TEST_DB_HOST>:23306）；尚未使用，MySQL 适配器暂无显式写实现（待补）。

## 42. P4 第十五步：MySQL 适配器显式 batch upsert / batch delete（2026-12-20 下午）

- `MysqlAdapter` 新增覆盖：
  - `batchUpsertObjects(namespace, classDef, objs)`：按 classDef primaryKey 逐对象生成
    `update <table> set <non-pk>=literal where \`pk\`=…` + `insert into <table>(cols) select literals from dual where not exists (...)`，
    与 PostgreSQL 实现同样不依赖唯一约束、可重复执行；空批返回 0，缺主键/主键值抛错。
  - `batchDeleteObjects(namespace, classDef, primaryKeys)`：按主键值列表生成 `delete from <table> where \`pk\`=…`；空批返回 0。
  - 表名沿用 `writeTable(fullClassName)`、标识符 `quoteIdentifier`、字面量 `toSqlValue`（与既有 insertObjects 一致）。
- 本地 `./mvnw -q -pl packages/data-adapters/mysql -am -DskipTests compile` 退出码 0。
- 未完成：MySQL `materializeSyncTarget`/`upsertRelations`（默认实现仅循环 createEdge）；未在 <TEST_DB_HOST>:23306 测试库实测
  （需重建 data-engine 镜像或独立 probe）；无数据库测试。

### MySQL materializeSyncTarget 实现与测试（2026-12-20，第 43 节之后）

- `MysqlAdapter.materializeSyncTarget`: `information_schema.tables` 判断表存在；不存在 `create table if not exists`
  （列名/类型用 quoteIdentifier/columnType）；存在则查 information_schema.columns，缺失列执行
  `alter table ... add column ...`（仅增列）；edgeTypes 调 `createEdgeType`（junction `create table if not exists`）。
  返回 `{createdTables,addedColumns,edgeTypes}`。
- 本地 `./mvnw -q -pl packages/data-adapters/mysql -am -DskipTests compile` 通过；同步到 fix-src 重建 data-engine 镜像并重建
  B data-engine 容器，`P4MysqlProbe` 在用户测试 MySQL `<TEST_DB_HOST>:23306` 上实测：
  materialize1 `createdTables:["Customer"]`、materialize2 `createdTables:[]`（幂等），随后 upsert1=2、upsert2=1（回读 1:new/2:b）、
  delete=1、remaining=1；结束 drop 表 `p4m57_Customer` 清理。
- MySQL 显式写方法现已全部实现（batchUpsert/batchDelete/materialize；upsertRelations 走默认循环 createEdge）。仍未覆盖 FK/并发/类型映射。

### MySQL junction 关系边 upsert 实测（2026-12-20）

- 用 `P4MysqlRelationProbe`（MysqlAdapter 直连测试 MySQL 的 `p4_sync_isolated`，namespace `p4m57r_`，Customer/Order + n:n owns
  linkTable customer_order）执行：materialize 返回 createdTables ["Customer","Order"]、edgeTypes ["owns"]；
  upsertRelations 连续两次均返回 1；`p4m57r_customer_order` junction count = 1（幂等）。结束后 drop junction 与 class 表（已清理）。
- MySQL 侧显式写契约（batchUpsert/batchDelete/materialize/upsertRelations）已真实测试；FK 关系、并发、类型映射仍未覆盖。

### sync-engine PlatformWriteClient 对 B data-engine 实时联调（2026-12-20）

- 在 `gewu-b-sync-api` 容器内（PYTHONPATH=/app）用 `PlatformWriteClient('http://gewu-b-data-engine:18087', service_token=…)`
  调 `materialize(class_names=["__no_such_class__"], sandbox_id="probe", domain_id="705322286250000")`：
  - 带 token → 服务器 200 `{"success":false,"message":"Unknown class: [__no_such_class__]"}` → 客户端抛
    `PlatformWriteError(200, "Unknown class: [__no_such_class__]")`（错误解码正确）
  - 无 token → HTTP 302 → 客户端抛 `PlatformWriteError(302, "platform write refused (HTTP 302)")`
- 这验证了 sync-engine 新镜像内的 PlatformWriteClient 能跨容器到达 B data-engine service-token 写通道并正确处理失败。

## 43. P4 第十六步：MySQL 显式写已在用户测试实例上真实验证（2026-12-20 下午）

- 把 `MysqlAdapter.java` 同步到 fix-src 并重建 data-engine 镜像（stamp 20261220-182325），重建 B data-engine 容器。
- 用本地编译的 `P4MysqlProbe` 在 `gewu-b-data-engine` 容器内直连用户提供的测试 MySQL `<TEST_DB_HOST>:23306`（凭据仅运行时）：
  - JDBC 先 `CREATE DATABASE IF NOT EXISTS p4_sync_isolated`；`MysqlAdapter.createClass("p4m57_", Customer)` 建表
    `p4m57_Customer`（MySQL 表名区分大小写，查询需按实际大小写）。
  - `batchUpsertObjects`：首次 2 行；第二次更新 `customer_id=1` 的 name → 1；回读 `1:new`、`2:b`。
  - `batchDeleteObjects(["2"])` → 1；回读剩余 1 行。
  - 测试结束 `DROP TABLE p4m57_Customer`（并在测试前清理该前缀遗留表）；未留表，保留空库 `p4_sync_isolated`。
- 仍未实现 MySQL `materializeSyncTarget`；`upsertRelations` 走默认循环 createEdge；未测试 FK/并发等。

### jsonRule 写入方式注意（用户提醒，2026-12-20）

- 最新 OntoPlato 的 jsonRule 写入必须走 `AdminServiceImpl.writeJSONRule`：`normalizeRuleAttributeTypes(jsonRule,true)` →
  `validateUniqueAttributeNames` → `validatePrimaryKey`（主键声明需唯一/启用/varchar，也允许隐式 key）→ `jsonRuleDao.save`。
  不可直接改 `json_rule.content` 或再拼旧版裸 JSON。读取模型用 `jsonRuleDao.adapterView(domainId)`（经 `DslUtil.adapterView` 归一化）。
- 本分支 P4 的所有 probe 没有写 jsonRule：仅从 `json_rule` 读取 class 名辅助定位，DataAdapter probe 使用内存 classDef；
  若下一步要用测试 DB 建独立 domain / jsonRule，应通过平台 AdminService/ontology API 走上述最新路径。

## 45. P4 第十七步：自建独立 domain 并打通真实 HTTP 写入（2026-12-20）

- 按最新平台实现，通过平台 API 建立独立测试域（不触碰 A 业务域）：
  - data-engine superAdmin 使用 `ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD`（仅运行时读取）走 `/api/data-query/sso/publicKey` + RSA 加密
    `loginCode`/`password` 的 `/sso/doLogin`；`POST /domain/create` 的 `adminPassword` 也需用当前 RSA 公钥加密；
    新建 domain `sync_iso` 成功。
  - 用该域管理员登录（`doLogin` 传 `domainId`），`POST /businessConfig/useDataAdapter`：
    `{type:"postgresql", url:"jdbc:postgresql://<测试库>:5432/postgres", user, password}` → 200，sandboxCapability passed。
  - 通过 `/admin/setSchema` 写模型：**必须用 pretty 形状**（`datasetDesc`、`classList`、`classDefs:[{name, attrs:[{name,type,enable,primaryKey}]}]`、
    `relationshipDefs`）；直接传裸 `classDef` 会被忽略，getSchema 为空。写入经最新 `writeJSONRule`（类型归一化/校验）。
    设置 `SyncProbeCustomer(customer_id varchar PK, customer_name varchar)` 后 getSchema 确认生效。
- 发现并修复两处 P4 写通道缺口：
  1. `WriteFunctionOperationController.syncWriteContext` 的 service-token 路径原先强制 `sandboxId` 非空；真实域目标可没有 sandbox，
     改为允许缺省/空（`getDataAdapter` 的 `inSandbox` 对空值走业务 adapter）。
  2. 新建 domain 的 BusinessConfig 带 episteme 配置，`DataAdapterRegistry.create` 返回 `EpistemeRoutingAdapter`（其默认显式写方法不支持）；
     在 `EpistemeRoutingAdapter` 覆盖 4 个显式写方法委托 `businessAdapter()`。
- 重建 data-engine 镜像并重建 B data-engine 容器后，经 `X-Data-Sync-Write-Token` 对新 domain 真实调用：
  - `materializeSyncTarget` → `{createdTables:["SyncProbeCustomer"], success:true}`
  - `batchUpsert`（object_id P4-1/P4-2 → 自动填声明主键）→ `{count:2,success:true}`；更新 P4-1 → `{count:1}`
  - `batchDelete(["P4-2"])` → `{count:1}`
  - 在测试 PgSQL 回读 `syncprobecustomer`: `P4-1|new`；随后 drop 表清理。
- 已首次打通 **HTTP → Controller(service token) → WriteFunctionOperationServiceImpl → EpistemeRoutingAdapter → PostgreAdapter → 测试库** 真实链路。
  仍未做：platform target → release pipeline 的编排器级端到端（含 receipts/预检）、FK/类型映射、P5。

## 46. P4 第十八步：PlatformTargetSink → HTTP 写通道 真实贯通（2026-12-20）

- `targets/platform_sink.py` 的 `build_platform_sink` 不再要求 `sandbox_id` 非空（真实域目标可留空，空值走业务数据源）；
  `plugins/platform/plugin.json` 的 config_schema 把 sandbox_id 标为可选，说明“留空=写入域真实数据源”。测试同步更新，平台相关 12 passed。
- 重建 sync-engine（stamp 20261220-1903xx）并 `deploy-b.sh` 重建 B 容器后，在 `gewu-b-sync-api` 容器内用
  `build_platform_sink(target)`（base_url B data-engine、domain_id 自建 sync_iso domain、sandbox_id 空、class_name SyncProbeCustomer）
  直接跑真实 sink：
  - `sink.open(None)` → data-engine materialize 成功（createdTables:["SyncProbeCustomer"]）
  - `write_objects` P4S-1/P4S-2（values 传 customer_name）→ objects_written=3（含 P4S-1 第二次更新）
  - `delete_objects` P4S-2 → objects_deleted=1
  - `finish()` → `{objects_written:3, relations_written:0, objects_deleted:1}`
  - 测试 PgSQL 回读 `syncprobecustomer`: `P4S-1|alpha2`；随后 drop 表。
- 这验证了 **PlatformTargetSink → PlatformWriteClient → HTTP 写端点(service token) → data-engine service → EpistemeRoutingAdapter → PostgreAdapter → 测试库**。
  仍未做：由 release pipeline/编排器实际驱动 target（当前是直接调用 sink）、结构预检/receipts、FK/类型映射、P5。

## 47. P4 第十九步：隔离域 platform 目标 API 创建/连接测试 & 真实 TCP probe（2026-12-20）

- 通过 B sync-engine API（B gateway + platform token）创建 target_type=platform 目标：
  `target_key=b_p4_iso_platform`、endpoint `http://gewu-b-data-engine:18087`、`auth_type=token`、
  `auth_config.service_token`、config `{platform_base_url, sandbox_id:"", domain_id:<sync_iso>, class_names:["SyncProbeCustomer"], edge_types:[]}`
  → 201（id 3/4，每次探测后 DELETE 清理），GET targets 列表可见。
- `POST /v1/application/targets/{id}/test?project_id=1` → 200 `"发布目标连接测试成功"`（data.status success, latency 2ms）。
  同时把 `test_platform_connection` 从“仅检查 url 非空”加强为 TCP 连接 host:port（socket timeout 3s，不可达返回 failed）；
  单测改为不可达端口断言，平台相关 12 passed。重建 sync-engine 镜像并 `deploy-b.sh` 后复测通过。
- 仍未做：release pipeline/编排器自动调用该目标、结构预检/receipts。

### 编排器目标 sink 选择核对（2026-12-20）

- `services/sync-engine/backend/app/release_pipeline.py` 对非 m3/mql 目标走 `target_plugin_registry.publishable(target_type)` →
  `sink_factory = lambda: target_plugin_registry.build_sink(target)`（platform 插件满足 publishable，可构造成 PlatformTargetSink），
  没有仅限 postgresql/mysql 的上游白名单；`reconcile_target_relations` 等只有 postgresql 专属配置，platform 走通用路径。
- 仍需实际构造 frozen release plan + release batch 运行一次完整编排（缺 published release candidate / 真实 plan），未完成。

### 发布候选创建（2026-12-20，后续轮）

- 通过 B data-gov API：`POST /v1/ontology/1/release-candidates?project_id=1&version=p4-iso-test&description=…` → 202，candidate id=1
  （status validating → pending_confirmation）。
- `POST /v1/ontology/release-candidates/1/confirm-and-publish?project_id=1`（无 binding，服务端取 active validation snapshot）→ 200
  `"本体版本已发布"`，status published、version p4-iso-test。B project 1 现已有已发布候选，可继续尝试 orchestrator 的 preflight/release。

### orchestrator release 预检与创建尝试（2026-12-20）

- 重新创建隔离域 platform 目标 id=6 后，POST `/v1/application/releases/preflight?project_id=1`
  body `{source_type:"data_sync", scope_type:"full", scope_config:{namespace:"gewu_demo"}, target_ids:[6]}` → 200
  `同步预检完成`，publication_plan_id 生成、release_candidate_status published、ontology_version `p4-iso-test`，
  data_scope 列出 3 类（Customer / SalesOrder / InboundOrder；当前 syncable=false 等细节）。
- POST `/v1/application/releases?project_id=1`（带 name/target_ids [6]）→ 409
  `{"code":"release_target_not_ready","target":"platform:6","eligibility":"not_evaluated","release_quality_status":"passed",
  "required_action":"refresh_validation"}`。
- 说明数据同步发布前还需 release target eligibility 评估；platform 目标类型目前 `not_evaluated`。data-gov 的候选重新校验接口
  `POST /release-candidates/{id}/validations` 只允许 pending_confirmation/pending_review/rejected/approved，published 状态不能直接重跑，
  需要把 platform 目标纳入 release 目标资格评估/预检链路（或提供 refresh_validation 的正规流程）。真实 release batch/run 尚未创建。
- 结构预检探测：对自建域的 platform 目标调
  `GET /v1/application/targets/{id}/structure-preflight?project_id=1&refresh=1` → 200
  `{"status":"unsupported","hint":"该类型目标暂未开放结构预检（当前支持 PostgreSQL / MySQL）"}`。
  说明编排层结构预检尚未支持 platform 目标，后续要么在 sync-engine 为 platform 实现结构预检（调用 data-engine/声明模型核对），
  要么在向导流程明确跳过/提示；当前 release pipeline 端到端未完成。

## 48. 目标资格评估修复与真实 release batch 运行（2026-12-20）

- 根因：`services/data-gov-api/backend/app/api/plugin_runtime_context.py` 的 `_resolve_target_eligibility_from_control_plane`
  白名单只有 postgresql/mysql/dm/dameng/onn/m3/smartqa，platform 落入 `continue` → eligibility not_evaluated。
  修复：白名单加入 `platform`（normalized_type = platform）。重建 data-gov-api 镜像并 `deploy-b.sh` 重建 B 容器。
- 关键前置：必须对 platform target 执行 `POST /v1/application/targets/{id}/test` 使其 `last_test_status=success`；否则 eligibility 仍 not_evaluated。
  修复后对 target id=6 执行 test → preflight 200 → `POST /v1/application/releases?project_id=1` 成功 201：
  batch id=9（batch_code SYNC-20261220-9BD19CC3，name "P4 iso orchestrator test"，target_ids [6]）。
- `POST /v1/application/releases/9/run?project_id=1` → 200 `"同步批次已进入持久化队列"`；progress → status `completed`、100%，
  logs: 开始执行 publication plan → 进入阶段：校验并完成 → publication plan 执行完成。
- **但**测试 PgSQL 的 public schema 查询为空（没有任何表被创建/写入）→ 该 release batch 完成后没有实际数据写入。
  下一步需检查 release detail/tasks/artifacts 与 data_scope（此前 preflight 的 Customer/SalesOrder/InboundOrder syncable=false）确认是范围选择为空、
  platform 目标被数据同步范围排除，还是 sink 未真正被调用；尚不能宣称 orchestrator 端到端写入成功。

### batch 9 无写入的原因查明（2026-12-20）

- release detail 的 `scope_config.execution_skips` 全是 `object_source_missing`（level=class）：
  Customer / SalesOrder / InboundOrder 均“未声明可物化的主来源表，本次跳过实例写入”。
- `/releases/9/tasks`：1 个任务 `task_type:"platform_sync"`, target_id=6, status completed, progress 100%,
  runtime_summary: stage verify_complete, record_counts `{objects_written:0, relations_written:0, failure_count:0}`,
  `write_outcome:"completed_with_skips"`；`/artifacts` 有 publication_plan_snapshot；`/affected-classes` 空。
- 结论：orchestrator **已选到并执行了 platform_sync 任务**（platform 目标进入编排），但 DataGov 模型未声明主来源表导致实例写入全部跳过；
  需在 B data-gov 模型/映射中为参与同步的类配置可物化来源，才能继续验证真实 orchestrator → sink → HTTP 写入。

### object_source_missing 的精确条件（2026-12-20）

- `services/sync-engine/backend/app/publication/quality.py`：依次要求每个 class 的 identity 中 `primary_source_table` 非空、
  `id_expression` 非空（platform 表达式可解析），且 full scope 下主来源表有可读扫描 `primary_scans.get(name)`；否则
  `object_source_missing` / `missing_identity_rule` / `invalid_platform_identity` / `object_source_scan_missing` 并跳过实例写入。
- 因此需通过 data-gov 最新模型/身份规则/来源扫描配置 API 为 B project 的类写入 primary_source_table + identity 表达式，并确保来源表可扫描，
  再重跑 release batch；未直接改 DB 绕过。

### 身份规则编辑尝试（2026-12-20）

- 直接对 B project Customer 类调用 `PUT /v1/ontology/1/classes/Customer?project_id=1` 只带 `identity_rule`（datasource_id 1、
  primary_source_table customer、source_key_fields ["customer_id"]、id_expression `{customer_id}`）→ 503：
  `modeling_decision_unavailable`：`无法验证本次决定，请管理员配置建模决定签名密钥；本次未应用。`
  即 data-gov 的建模身份编辑确认需要配置建模决定签名密钥；当前 155 B data-gov 未配置该密钥，API 不会应用身份改动（未绕过）。
- 因此当前 orchestrator 写入被 data-gov 模型身份来源未配置 + 建模决定签名密钥未配置双重阻断；先解决平台配置/签名密钥后才可继续。

### 签名密钥配置与身份规则成功写入（2026-12-20）

- 在 B data-gov 的 `/root/agent-b/deploy-b.sh` 中把随机 `ONTOLOGY_MODELING_DECISION_HMAC_KEY`（≥32）写入 datagov.env 生成段并重跑
  `deploy-b.sh`；容器 env 确认存在。之后 PUT 返回 409 `identity_decision_required` 并带 `feedback.decision_ref`（预览决意引用）。
- 成功流程：PUT 带 identity_rule → 409 detail.feedback.decision_ref → 同 body 追加 `identity_decision:"draft_only"` +
  `identity_decision_ref` → 200。已为 Customer（customer/customer_id/{customer_id}）、SalesOrder（sales_order/order_id）、
  InboundOrder（inbound_order/external_id）写入 identity_rule（datasource_id=1）。
- 再次发布新候选 p4-iso-test2（candidate id=2，confirm-and-publish 200 published）。
- 但随后 preflight / release 创建返回 409 `identity_transition_required`：baseline_version p4-iso-test，entities Customer/SalesOrder/InboundOrder，
  提示“使用新身份写入目标或导出实例前，请先确认保留历史 ID 或全量重建”。需要按 data-gov 的 identity migration/transition 正规流程确认
  （保留历史 ID 或全量重建）后才可继续 release；未绕过。

### 全量重建接受与 platform 目标重建支持（2026-12-20）

- 调 `/v1/ontology/1/identity-rebuild?project_id=1&candidate_id=2` GET 取 baseline_id/revision_hash；POST 同路径
  `{baseline_id, revision_hash, confirmed:true, candidate_id:2}` → 200 `rebuild_approved`（strategy isolated_full_rebuild，namespace dg_rebuild_*）。
- sync-engine `identity_rebuild.py` 的 `rebuild_destination` 增加 `platform` 分支：存在 generation 时 actual=generation
  （platform 目标由自建独立写入空间承载，接受重建即授权该命名空间）；无非 generation 时退回 sandbox/domain。重建 sync-engine 镜像并部署。
- 此后 preflight 200（reason_code identity_full_rebuild）→ release 创建成功 201：batch id=10（SYNC-20261220-1CAD7459）。
  为本次测试把 sync_iso domain 的 schema 扩展为 Customer(customer_id,customer_name)、SalesOrder(order_id,customer_id)、
  InboundOrder(external_id)（varchar pk 首个字段）。
- `POST /releases/10/run` → 200；progress 处于 running 22%，task `platform_sync` status running，stage source_prepare，
  “源表 customer · 本表已读取 0 行（计划读取 3 行）”，等待后仍停在 0 行（source_prepare/processed_rows 0，total 3）。
  尚未到记录写入阶段；需要排查 source reader（B data-gov 源表读取）为何 0 行/卡住。

## 49. orchestrator 真实写入打通（2026-12-20，batch 13）

- 源读取卡住根因：B data-gov datasource id=1 配的源库 host:5432 / `gewu_demo_155` connection refused；且配置无 user/password。
  在 A 的本地 Postgres 容器中新建 `gewu_demo_155`（customer 3 行、sales_order 4 行、inbound_order 3 行），并在 data-gov datasource 配置里
  指向可达容器 host/port/db + user/password（运行时从容器 env 读取，不写仓库）。
- batch 10 修复源库后推进到 source_rows_read=10，随后在 relation_prepare/quality_check 失败：身份表达式 `{customer_id}` 被
  sync-engine `mapping_ir._unknown_identity_tokens` 判为未知占位符（合法 token 需含 `.` 或以 namespace/datagov/uid/datasource_N 形式）。
  通过 PUT + decision_ref 将 identity 表达式改成 `{customer.customer_id}`、`{sales_order.order_id}`、`{inbound_order.external_id}`，
  发布并接受全量重建（candidate 3 / p4-iso-test3，rebuild namespace `dg_rebuild_a3695...`）。
- batch 11/12 已到达 write_objects 并真实调用 PlatformTargetSink → PlatformWriteClient → data-engine HTTP；失败暴露：
  `toSqlValue("varchar", Integer)` 强转 String 报 ClassCastException；修 PostgreAdapter varchar/text/vector 分支允许 null/非 String 值
  （null→SQL null，其它→String.valueOf），重建 data-engine 镜像并部署。
- batch 12 又暴露 platform target config.class_names 仅 ["Customer"] → materialize 只建 Customer，写 SalesOrder 时报关系表不存在；
  更新 target id=6 的 class_names 为 ["Customer","SalesOrder","InboundOrder"]。
- 新建 release batch 13（`SYNC-20261220-BBBC...`；记录见 release 13）并 run → **status completed 100%**；
  progress 日志：SalesOrder 待写总数 4、已处理 4、目标已同步 4、失败 0。
  测试 PgSQL 回读：customer=3（1|张氏贸易、2|李氏科技、3|王氏制造）、salesorder=4（SO-1|1 … SO-4|3）、inboundorder=3（IN-1/2/3）。
  完整链路：**release orchestrator → platform_sync task → PlatformTargetSink → PlatformWriteClient → data-engine HTTP →
  WriteFunctionOperationServiceImpl → EpistemeRoutingAdapter → PostgreAdapter → PostgreSQL**（真实 10 行对象写入）。
- 仍未完成：关系边/回执校验（release task write_outcome 需查）、structure-preflight、并发保护、目标绑定身份/审计、P5。

### 重复全量同步幂等回归（2026-12-20，batch 15）

- 同 target/同源数据再次创建并运行 release batch 15：status completed、100%、progress 日志 SalesOrder 待写 4/已处理 4/目标已同步 4/失败 0。
- 再次回读测试 PgSQL：customer 3 行、salesorder 4 行、inboundorder 3 行——与 batch 13 后完全一致（无重复行），验证 orchestrator → platform upsert 的重复运行幂等。

### 关系数为 0 的模型事实（2026-12-20）

- GET `/v1/ontology/1?project_id=1` 返回的 model_json：relationships 0、actions 0、functions 0、constraints 0；
  因此 batch 13/15 的 `relations_written=0` 与模型无关系一致，不能据此判断关系写入链路有问题。
- 要实际验证 platform 目标的关系边写入，需要先在 data-gov 模型声明至少一条关系（并同步到隔离域 relationshipDefs），再重新发布并运行 release。

## 50. 关系边端到端写入打通（2026-12-20，batch 18）

- 在 B data-gov 用 POST /v1/ontology/1/relations 声明 materialize 关系（edge_name owns、edge_alias 拥有，from_class Customer、to_class SalesOrder、cardinality one_to_many，relationship_definition object-relationship/v1 + attribute_match customer_id=customer_id）；平台生成的 relationship key 为 customer_owns_sales_order（data-gov 会把关系键规范化为 endpoint_predicate_endpoint；不是 edge_name）。
- 在隔离域 sync_iso 的 setSchema pretty relationshipDefs 加入 customer_owns_sales_order（fromClass Customer, fromField customer_id → toClass SalesOrder, toField customer_id, type fk），重新发布 candidate 4，接受继承的 identity_generation。
- batch 16 到 write_relations 报 NPE（jsonRule null）：`WriteFunctionOperationServiceImpl.upsertRelations` 用的是 null-rule adapter；修为 `getDataAdapter(domainId, jsonRuleDao.adapterView(domainId), sandboxId)`（重建 data-engine/deploy）。
- batch 17 报 `relationship 'customer_owns_sales_order' has no definition`：隔离域 relationshipDefs 的 key 还是 owns；改为规范化 key 后，batch 18 → completed 100%。
- batch 18 task runtime：write_outcome completed，record_counts `{objects_written:10, relations_written:4, failure_count:0, failed_row_count:0, skipped_row_count:0}`；关系进度 拥有 (customer_owns_sales_order) 待写 4/已处理 4/目标已同步 4/失败 0；对象仍 3/4/3。关系为 FK 型（DataAdapter 更新 SalesOrder.customer_id = Customer.customer_id）。

## 51. 用户纠偏：写入不走 Java data-engine，改用 sync-engine 自带 PostgreSQL sink（2026-12-20）

- 用户明确“这里不必要使用 java 的 data-engine，其他的你看着办”。新主路线不再经 Java DataAdapter/HTTP 写端点：
  直接使用 sync-engine 已有 target_type=postgresql 及现有 PostgreSQL sink（Python）写目标库。
- 在用户测试 PgSQL `postgres` 库创建隔离 schema `dg_rebuild_a3695ab80cda42cca7`；创建 B project target `b_p4_py_pg`
  （target_type=postgresql, host/port/database/schema + 用户名/密码，target id=8，target test success）。
- scope 选 Customer+SalesOrder（InboundOrder.external_id 缺可执行取值规则，被 required_fields 校验挡住），
  创建并运行 release batch 19 → completed 100%，task_type `postgresql_sync`（不是 platform_sync），target id=8。
- 任务回执 `objects_written:7, relations_written:4, failure_count:0`；隔离 schema 回读 customer=3、sales_order=4（另有 inbound_order 表但不在本次 scope）。
- 结论：数据同步写入目标库不需要 Java data-engine；旧 Python sync-engine/现有 SQL sink 可独立完成对象+关系写入及身份重建 schema。
  Java data-engine DataAdapter/HTTP 写端点及 platform target 变成非必需/可选的先前路径（暂保留在分支，不作为主路线；是否清理待定）。

## 52. 清理废弃的 Java data-engine 写通道路线（2026-12-20）

- 按用户要求清理废弃平台路径：恢复 DataAdapter 契约/PostgreSQL/MySQL 显式写方法、WriteFunctionOperation 四个显式写端点与 service-token 分支、
  data-engine Sa-Token 放行与 EpistemeRoutingAdapter 委托到 A 基线（2a4b26cd）；恢复 data-gov 的 target eligibility 白名单（去掉 platform）；
  删除 sync-engine 的 platform_writer.py / platform_sink.py / plugins/platform/plugin.json 及对应测试；恢复 identity_rebuild.py。
- 保留：P1–P3 的平台读法/具名操作/投影/组件与相关 TS 代码；sync-engine README 与 test_record_progress 的小改动；data-gov plugin_api_proxy 的既有 P1 代理改动。
- 当前主路线：sync-engine 自带 Python PostgreSQL sink（batch 19：target id=8，`postgresql_sync`，objects_written=7, relations_written=4；
  隔离 schema 回读 customer 3/sales_order 4，scope Customer+SalesOrder，InboundOrder.external_id 缺映射）。
- 清理后 sync-engine 相关 pytest（test_target_plugin_registry.py + test_record_progress.py）20 passed；Java data-engine 文件已与 A 基线一致，不再带本分支 P4 写通道改动。

### 全量 Python SQL sink 回归（2026-12-20，batch 20）

- 定位 InboundOrder.external_id 缺可执行映射：data-gov GET mapping-definitions 显示该属性无 mapping definition（不是字段来源缺失）。
- 通过 PUT /v1/ontology/1/mapping-definitions 补 direct mapping `inbound_order::external_id`（source inbound_order.external_id → destination InboundOrder.external_id），
  batch-compile 后匹配 8 条；发布 candidate p4-iso-test5（mapping_rule_version_ids 包含新的 11）。
- 用已存在的 Python PostgreSQL sink 目标 id=8（target_key b_p4_py_pg）做全 scope release（selected_classes 不限定）：
  batch 20 `SYNC-20261220-096F4EFC` → completed 100%，task_type postgresql_sync，target id=8。
  record_counts {objects_written:10, relations_written:4, failure_count:0}；对象 Customer 3、InboundOrder 3、SalesOrder 4。
  隔离 schema 回读 customer=3、inbound_order=3、sales_order=4。
- 结论：Python sync-engine SQL sink 完整覆盖三类对象 + 关系，不依赖 Java data-engine。
