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

- 平台面板类型表的真实组装入口在 **packages/workbench-server/src/services/product-panels/type-table.ts** 的 eadPanelTypeTable(owner, viewer)：platformTypeEntries() 从 @ontomato/contracts/platform-object-types 的 platformObjectTypes 生成；再追加业务对象类型（createOntologyModelReadAdapter）、域 Action（createActionReadAdapter 的 objectActions）以及结果形状 platformReadResultShapes。HTTP 入口为 packages/workbench-server/src/api/routes/app-builder.ts 的 GET /app-builder/type-table。
- 因此新增同步读法的改动面为：在 packages/contracts/src/platform-object-types.ts 注册 platform:SyncBatch/platform:SyncTarget/platform:SyncPlan 及 reads（引用新的结果形状，或在 platformReadResultShapes 里声明），在 **packages/workbench-server/src/services/product-panels/server-operations.ts** 注册对应 server operation handler（读/写），把 handler 的数据访问放到新的 services/product-panels/data-sync-reads.ts（或复用 data-gov-api 的服务器间授权调用），并补 workbench-server 单测/集成测。
- 现分支基于 9e73975b，没有后续 1b00dcc0 里的 WorkbenchPanelReads.java（Java 侧通用 read 注册器）；本分支的平台读法类型表在 TS（上述）定义与执行，Java 主要负责业务对象/动作/Function 的具体数据与能力接口。B 应先在 TS 层补同步读法/操作类型，handler 通过 data-gov-api 现有 HTTP 契约取数据（服务间令牌 + 当前 viewer 身份），避免改 Java 数据引擎。
- 下一步首个小切片：注册 platform:SyncBatch 的 list 读法（参数 project_id/status/page/page_size，结果形状 SyncBatchList，handler 调 data-gov-api 的 /api/v1/data-sync/runs 或 /api/v1/application/releases 当前 viewer 授权会话），把 datagov-data-sync-state 投影的 data 加上该读法并在域组件里用它取列表；跑通后再扩到 record/progress/preflight 与操作。

## 7. 读法声明格式（第二轮调研）

- 平台对象读法按领域分文件在 packages/contracts/src/read-owners/*.ts，以 OwnerObjectDeclaration（describeType(...), eads: {...}, operations: [...]）声明，最终由 ssembleReadOwners(...) 合入 platformObjectTypes / platformReadResultShapes / platformOperationOwners。示例见 ead-owners/skills.ts：query: { source:"type", parameterMode:"fixed", params:{search:"keyword",...}, result: sdkResults.panelRecordQuery }、ecord: { source:"object", parameterMode:"fixed", params:{}, result: sdkResults.panelRecord }。通用列表/记录结果可直接复用 sdkGenericPanelReadResultShapes 的 panelRecordList / panelRecord / panelRecordQuery（无需新结果形状）。
- 因此最小切片的声明可写成 ead-owners/ 新文件 dataSyncTypes（或加入既有 products/governance 文件）并在 platform-object-types.ts 的 ownerTypes 中展开：platform:SyncBatch 的 list（source:"type", params: { project_id, status?, page?, page_size? }, result: sdkResults.panelRecordQuery 或 panelRecordList）、ecord（source:"object"）。
- 需同时把新参数名（project_id 等）注册到读取参数定义（见 platform-read-declarations.ts 的 eferenceReads / params 类型），并在 packages/workbench-server/src/services/product-panels/server-operations.ts 注册读 handler（按 eadOwner/operation 映射，execute 用 viewer 凭证调 data-gov-api）；最后把 datagov-data-sync-state 投影 data 与域组件改为使用该读法。
- 本轮仅完成声明格式/接入点核对，未改平台代码；下一轮按此实现 platform:SyncBatch.list 并跑 contracts + workbench-server 相关单测。
