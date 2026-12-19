# 格物 · 数据同步（B 模块）S0 盘点与接入设计

2026-12-19。范围：`services/sync-engine`（执行/状态事实源）与 `services/data-gov-api`（已授权的治理代理）中的「数据同步」能力，在格物应用内以平台产品层（域组件 → 投影 → 面板 → 应用入口）接入。建模、来源映射/发布、目标库物化与批量写入属于 A 或平台，B 只消费它们给出的结果。

## 1. 原版页面与入口（全部在 `services/sync-engine/frontend/src`）

| 原组件 | 触发条件 | 作用 | 复用方式 | 阻塞等级 |
| --- | --- | --- | --- | --- |
| `views/v2/SyncV2Layout.vue` | 任意 `/start` 等入口 | 导航壳（概览/API 源/同步任务/同步编排/数据工具）与项目上下文 | 原样进入域组件；去掉 iframe/宿主导航 | 否 |
| `views/v2/SyncRunsV2.vue` | 「同步任务」 | 批次列表、筛选分页、实时刷新、批次详情抽屉入口、删除执行记录 | S1 第一优先，只读 + 已授权操作 | 否 |
| `views/v2/BatchDetailDrawer.vue`、`SyncProgressDetail.vue`、`SyncOverallProgress.vue`、`IdentityConflictDetails.vue`、`SyncBatchAction.vue` | 选中批次/轮询 | 阶段、读写/跳过计数、失败明细、重试/取消/恢复入口 | S1/S3；敏感字段按平台权限裁剪 | 否 |
| `views/v2/StartSyncV2.vue`、`TargetsV2.vue`、`AddTargetModal.vue`、`TargetActions.vue`、`TargetStructureReviewModal.vue`、`TargetIndexDrawer.vue`、`AddTargetModal.vue` | 「概览」「同步」 | 目标引用、连接测试、结构预检/资格、目标结构维护 | S2 只读校验与预览；目标配置写操作不进入第一阶段 | 写操作待平台能力 |
| `views/v2/SyncWizardV2.vue`、`FrozenReadSources.vue` | 选择已发布版本后 | 范围选择、冻结来源、发布计划校验/预检、确认、创建批次、进度 | S2/S3：计划校验/预检先跑；真实执行须已批准隔离目标 | 写操作待平台能力 |
| `views/v2/ApiSourcesV2.vue`、`DataToolsV2.vue`（手工导出、MQL、元数据、语义 JSONRule） | 「API 源」「数据工具」 | API 采集、外部本体/语义同步、人工导出 | 非本次默认写入范围，不得随「数据同步」一并迁入 | 按业务边界移出 |
| `views/v2/FlowsV2.vue`、`DagEditorModal.vue`、`ScriptEditorDrawer.vue`、`ScriptCodeEditor.vue`、`ExecutionRunDrawer.vue` | 「同步编排」「脚本执行」 | DAG/脚本执行、调度、运行记录 | S4 调度接入另列；不在第一版 | 依赖调度/执行身份 |
| `views/v2/SqlExportProgressModal.vue`、`TargetIndexDrawer.vue` | 导出/索引维护 | 低频导出、目标索引 | 后续按同口径投影；不阻塞 S1 | 否 |
| `components/sync/SyncErrorDetail.vue`、`utils/syncProgress.js`、`utils/syncRunAccounting.js`、`utils/syncTiming.js`、`views/v2/v2Utils.js` | 详情/进度 | 失败分类、进度文案、计数口径 | 随原组件一起复用，不重写口径 | 否 |

原版 `App.vue`/`main.js` 是全屏 SPA 壳（Pinia + vue-router createWebHistory + Antd）；融合时由域组件内部用 **memory history 的嵌套 Vue 应用**承接，不取代宿主路由，不整页 iframe。

## 2. 读法与操作清单（从原前端调用点反推，端点以同步引擎/治理后端实现为准）

### 2.1 读（第一批 S1 只读）

| 读 | 原调用 | 说明 |
| --- | --- | --- |
| 目标/概览 | `application.getOverview` → `GET /api/v1/application/overview?project_id=` | 首页概况与目标列表 |
| 目标列表 | `application.getTargets` → `GET /api/v1/application/targets?project_id=` | 目标引用与资格 |
| 批次列表 | `application.getReleases` → `GET /api/v1/application/releases?project_id=` | 分页/筛选/搜索 |
| 批次详情 | `GET /api/v1/application/releases/{batch_id}?project_id=` | 状态、阶段、计数、关联版本 |
| 进度/任务 | `GET .../releases/{batch_id}/progress`、`/tasks` | 轮询进度与任务 |
| 失败明细 | `GET .../releases/{batch_id}/row-problems`、`/identity-conflicts` | 脱敏失败原因与定位引用 |
| 已发布版本 | `GET /api/v1/.../ontology-versions`（治理后端） | A 的正式发布结果，不在同步侧重发/补签 |
| 计划校验/预检 | `POST /api/v1/application/releases/preflight`（只校验不执行） | 目标资格、结构、范围影响 |

### 2.2 写（S2/S3，先列清单不启用）

| 操作 | 原调用 | 前置条件 | 平台现状（155 核对） |
| --- | --- | --- | --- |
| 目标引用登记/更新/测试 | `POST/PUT/DELETE /api/v1/application/targets…` | 目标配置与连接由平台授权管理 | 同步引擎自有表存在；目标数 0 |
| 创建发布批次 | `POST /api/v1/application/releases` | 可信发布回执 + 冻结计划 + 目标资格 ready + 确认 | 同步引擎无平台登记的具名操作 |
| 校验/预检计划 | `POST /api/v1/application/releases/preflight` | 只读；不写业务数据 | 需先补 A 侧发布回执/计划契约 |
| 启动/重试/取消/暂停/恢复 | `POST .../releases/{batch_id}/run|retry|cancel|pause|resume` | 已确认批次 + 执行身份 + Worker 消费 | 155 同步引擎为 `DATA_SYNC_CONTEXT_MODE=offline`，无 Worker 融合消费证据 |
| 结构预检/迁移 | `GET .../targets/{id}/structure-preflight`、`POST .../structure-migrate` | 显式结构物化（平台 DataAdapter 能力） | 平台侧能力待 A/平台逐项登记，B 不私接数据库 |

## 3. 复用 / 待适配 / 缺平台能力

**可复用（不改口径）**：同步引擎后端全部执行链、租约、重试、断点续跑、回执、失败记账；原 Vue 组件与 CSS（`views/v2`、`utils/syncProgress*`）；`data-gov-api` 的插件代理与项目域授权（`verify_project_access`、`platform_bridge.py` 的域绑定会话）。

**待适配（B 做）**：

- 原 SPA 的 `vue-router`/Pinia/全局 Antd 由域组件内部嵌套应用承接，路由改 memory history；宿主页面 URL 不变。
- 原 `utils/request.ts` 的 `accessToken`/`currentProjectId` 改由面板 ops 注入；禁止读旧 iframe 的 `tk`/`token` 查询参数或项目选择器。
- 原页面是「整页」：去掉 `SyncV2Layout` 的全屏布局与重复导航；列表/详情/预检以同一格物应用内的面板承载。
- 原组件里所有写按钮按「读/写分权 + 显式确认」门控；未取得平台登记操作前保持禁用并解释原因。

**缺平台能力（截至 2026-12-19 155 实测）**：

- 平台类型表（49 个对象类型）中**没有任何**同步批次/目标/发布计划的读函数或写操作；原前端能看到的 `platform:*` 读法只有本体、对象、Agent 等，与同步无关。
- 155 的 `data-gov-api` 镜像没有打包/挂载同步前端静态资源（`/apps/app-datagov-workbench/sync/` 404），也未注入 `DATA_SYNC_SERVICE_*` 代理配置；`sync-engine` 仍为 `offline` 上下文模式，`datagov_sync.data_sync.release_batches` 为 0。
- 平台尚无「同步批次/目标」对象类型，也无 `业务库显式物化 / 批量 upsert / 关系边 / 批量删除 / 调度授权` 的已登记操作可绑定；B 按文档要求只做只读与隔离契约验证，不降级为私接目标库。

## 4. B 模块交付形态（本仓 `applications/gewu-data-sync/`）

```text
applications/gewu-data-sync/
  application.json                 # 仅 B 自己登记联调用应用；A 的格物应用入口由 A 汇总
  components/gewu-data-sync/       # 域组件源码（component.json/html/mjs）→ component register
  panels/gewu-data-sync/           # panel.json/html/mjs/css → 面板
  projections/gewu-data-sync-state.json   # 绑定域组件的投影
  scripts/                         # 构建域组件（把原 Vue SFC 打成单模块）
```

数据路径：原 Vue 组件（域组件）→ `inject('gewu.dataSync.ops.v1')`（面板 module 提供）→ 平台同源代理 `/apps/app-datagov-workbench/api`（现有授权会话交换）→ 同步引擎 / 治理后端 → 投影回组件。域组件只接收数据/发出事件；不在组件里直连同步引擎或数据库，不复制旧本地令牌。

## 5. 下一步

1. 用仓内夹具在 155 上跑通 `test_platform_handoff.py`、`test_publication_plan_contract.py`、`test_release_progress.py`、`test_record_progress.py`（专属测试库，先只读）；记录基线。
2. 落 B 的第一版域组件 + 面板 + 投影，接 155 的 `data-gov-api` 只读批次列表与详情（`SyncRunsV2` + `BatchDetailDrawer`）。
3. 补计划校验/目标资格/影响预览/无资格阻断（只读）并在 155 实页核对。
4. 待 A 给出正式发布回执/计划与平台批量写入能力后，再接隔离目标执行、回执、取消/重试/对账。

## 6. 截至 2026-12-19 19:20 的落地与验证记录

### 6.1 分支与 155 环境（核对结果）

- 远端没有 `feature-datagov-fusion-fix`；`git ls-remote` 只有 `feature-datagov-fusion` @ `1b00dcc0`。本工作从该最新提交切出 `feature/gewu-data-sync-b`，未改写共享分支历史。
- 155 既有部署目录 `/data/ontoplato-fusion` 未改动。B 在 155 独立建了数据目录 `/data/gewu-b-src`、独立数据库 `datagov_b`（`datagov` 的 19:06 快照）与 `datagov_sync_b`、以及独立容器 `gewu-b-datagov-api` / `gewu-b-sync-api` / `gewu-b-sync-worker` / `gewu-b-gateway`（host 端口 13080）。A 的 `ontoplato-fusion-*` 容器和应用数据未重启、未覆盖。
- B 的 `data-gov-api` 与 `sync-engine` 镜像用本分支源码在 155 上以 `ontoplato-data-gov-api:deploy-amd64`、`ontoplato-sync-engine:deploy-amd64` 构建（与 A 的 `data-gov-api` / `sync-engine` 镜像 tag 不同）。
- 在 `datagov_b` 上登记了 B 自己的产品资源：域组件 `domain-component:32b5d889-fc93-446f-b6f8-94987a222182`（r2）、投影 `gewu-data-sync-state`（r1）、面板 `gewu-data-sync`（r1）、联调应用 `app-gewu-data-sync`（`/applications/app-gewu-data-sync`，入口「数据同步」）。另给管理员角色补了该入口/面板/投影/组件的 USE/ENTER 授权（只增本模块目标）。

### 6.2 B 模块已实现

- **域组件** `applications/gewu-data-sync/components/gewu-data-sync/`：Vite 把原版 `SyncRunsV2`、`SyncWizardV2`（data 模式）、`StartSyncV2`（含 `TargetsV2` 等）与原 CSS 打成一个 ESM 域组件（1.5 MB，CSS 内联 50 KB，仅 `vue` 为外部依赖）。原 `@/utils/request` 用别名替换为本目录的 `request-bridge.js`，所有读写经 `inject('gewu.dataSync.ops.v1')` 交给面板 module；域组件 bundle 内 **0 个** `fetch(`/`XMLHttpRequest`/`EventSource`/`WebSocket`/`/api/` 直接调用。用 memory history 嵌套 Vue 应用承接原 vue-router（不改变宿主 URL、无 iframe）。
- **投影** `gewu-data-sync-state`：`componentId` 绑定上述域组件，`data: {}`、`inputs: {}`、`outputs: {}`、`operations: {}`。
- **面板** `gewu-data-sync`：`projection slot="sync"` + panel module 提供会话交换（`POST /api/datagov-session`，`tk` 从平台 `data_agent_token` 读取，不清空/不复制旧治理令牌）、域项目解析（优先响应中的 projectId，缺省时读授权项目列表）、同源 API 请求。`apiBase` 默认 `/apps/app-datagov-workbench/api`，可用 `localStorage["gewu.dataSync.apiBase"]` / `window.__GEWU_DATA_SYNC_API_BASE__` 在联调环境指向独立代理。
- **应用入口（B 联调用）** `applications/gewu-data-sync/application.json`：面板 id `gewu-data-sync`，路径 `/applications/app-gewu-data-sync/data-sync`。正式格物应用入口由 A 汇总（B 未改 A 的应用/声明）。
- **导航**：面板内保留原版「同步任务」列表页；最小导航「同步任务 / 发起同步」进入原 `StartSyncV2` 概览——「数据发布」卡片 → 原 `SyncWizardV2`（data 模式）目标选择 → 发布范围/预检/执行确认流程。

### 6.3 在 155 上实际验证的证据

| 验证 | 结果 |
| --- | --- |
| 契约单测（在 B sync-engine 镜像内，155）：`tests/test_platform_handoff.py`、`test_publication_plan_contract.py`、`test_release_progress.py`、`test_record_progress.py` | **151 passed**（1.4s；先补 pytest/pytest-asyncio 到 155 测试依赖目录） |
| 修掉的两处分支既有失败 | `test_record_progress` 期望缺少 `released` 字段（与 `record_progress.py` 现有快照不一致）；`README` 契约测试要求字面量 `data-sync-plan/v1`。均为测试/文档漂移，已最小对齐。 |
| 新增 B 单测 `scripts/gewu-data-sync-bridge.node-test.mjs` | **4 passed**：查询串/错误脱敏口径、bundle 无直连 API、组件/投影/面板/应用 id 一致 |
| 仓库布局测试 `scripts/repo-layout.node-test.mjs` | **5 passed**（无私有地址、application 声明、文档约束） |
| 155 浏览器实页（headless Chromium，直连 155 平台） | 打开 `#/applications/app-gewu-data-sync` → 正常进入「数据同步」面板（原 `SyncRunsV2` UI，无 iframe）；列表读取 `GET /v1/data-sync/runs?project_id=1...` 返回本模块夹具批次（3 条，状态成功/失败/部分完成）；点「详情」→ `GET /v1/application/releases/1?project_id=1` 200，抽屉「同步详情」打开；点「发起同步」→ `StartSyncV2` 概览显示目标系统（占位目标已登记）→「开始数据发布」→ `SyncWizardV2` 显示目标卡/本体发布版本下拉 →「下一步」→ 调 `POST /v1/application/onn-sync-runs/preflight` 返回 409，页面显示「目标系统连接测试未通过，无法继续同步：[Errno -2] Name or service not known」且「下一步」禁用（无资格明确阻断）。 |
| 数据说明 | 155 的 `datagov` 快照中发布候选为 0（模型 `gewu_demo` 仅 draft）、原 `data_sync.release_batches` 为 0；列表看到的 3 条是 **B 的联调只读夹具**（`B-FIXTURE-0001..0003`，明确标注「夹具」，无 release_jobs，不会触发 Worker），不是真实同步结果。占位目标 `b_fixture_blocked_pg` 指向 `placeholder.example`（不可达，不会写任何库），仅用于资格阻断验证。**未执行任何真实写入/发布**。 |

### 6.4 仍缺的能力（需 A/平台明确负责人）

| 能力 | 证据（分支 `1b00dcc0` + 155 实测） | 影响 |
| --- | --- | --- |
| 平台同步读法/具名操作 | 155 的 `panel type --all` 共 49 个对象类型，**无** sync/release/batch/target 读法或操作；投影 `data` 只能绑平台对象类型读法，故 B 采用域组件 + 注入 ops（读经由平台同源代理与现有授权通道） | 若要求全部走声明式投影读法，需平台/能力属主补充同步对象类型与操作；当前版本仍以域组件直接承载 |
| 显式物化 / DataAdapter 批量 upsert / 关系边 / 批量删除 | `DataAdapter.java` 仅读 DSL 与沙箱 Action 写能力（`supportsSandbox`/`supportsWriteActions`/sandbox 写入），无 materialize / batch upsert / batch delete API；controller 无对应 REST 入口（检索 `materializ|batchWrite|upsertObjects` 只命中市场与 SQL CTE 的无关代码） | **阻塞 S3**：不能按落库红线在不私接目标库的前提下执行真实目标写入或对账 |
| 调度授权与执行身份 | 平台有 Trigger/工作流，但没有同步引擎调度适配器；sync-engine 的 `execution_schedules` 是自身表，需浏览器或自身 worker 运行 | **阻塞 S4**：定时同步目前无法做到「脱离浏览器、平台登记执行身份」 |
| 可信发布回执 / 计划 / 语义快照 | 155 `datagov.ontology_release_candidates` 为空、`ontology_versions=0`；`data-sync-plan/v1` 校验器在 sync-engine 已有，但没有可消费的正式发布结果 | **阻塞 S2 正向路径**（只能验证无版本/无资格/连接失败等阻断路径） |
| 获批隔离目标 | 155 无已批准隔离业务库目标；B 仅有不可达占位目标 | **阻塞 S3** 的目标写入验收 |

> **当前 B 实现的已知偏差（须与 A/平台确认）**：本版把授权会话交换与同源 `fetch` 放在面板 `panel.mjs` 的 ops 提供者中，域组件 bundle 本身不含直接网络调用。这与 A 在 155 的 `gewu-modeling` 面板做法一致、可在旧版 155 上运行，但新版 `checkAuthoringScript` 对 **panel module 也会**执行 `checkAuthoringDirectApiCalls`（`packages/contracts/src/panel-module.ts` 第 1127 行），因此本版面板 module 不能通过最新平台（新 SDK）的 `panel check`，也不满足「前端不直连治理 API」。彻底合规需要平台补充同步读法/具名操作（上表第 1 项），或由 A 明确登记的服务适配通道；本版定位为联调可运行版本，不把它当成最终合规形态。

### 6.6 补上的越权阻断（B 自己范围内）

实测发现 `data-gov-api` 的 `PluginApiProxyMiddleware` 只校验「已登录」，就带内部令牌把请求转给只按 `project_id` 过滤的 sync-engine：用管理员令牌请求 `GET /v1/application/releases?project_id=2` 曾返回 **200 空列表**（项目 2 不存在），普通登录用户也能改 `project_id` 读别人的批次/目标。已在 `services/data-gov-api/backend/app/middleware/plugin_api_proxy.py` 增加「按与首方项目 API 同一口径的 `verify_project_access`」校验（DTO 令牌解出 User，再在会话中校验项目可见性；失败返回 404，不泄露项目存在性）。重建 B 的 `data-gov-api` 镜像并在 155 复测：无权/不存在项目 `project_id=2` 的 releases 由 200 改为 **404**（`Project with id 2 not found`）；无令牌 401；管理员自己的 `project_id=1` 仍 200 且夹具列表可见。该修复对同步前端代理的所有 project-scoped 请求生效（包括 POST body 中的 `project_id`）。

### 6.5 B 模块配置与初始化依赖清单（交付 A 汇总）

1. 资源登记（顺序）：`component register`（域组件，本次 id 见上，可设 `publicationAccess: {kind:"domain"}`）→ `PUT /api/product-projections/<id>` → `PUT /api/product-panels/<id>`（155 旧版面板 API 的 `content` 需带 `html`/`module`/`style`，而非新版源码的独立 `panel.html`/`panel.css` 分发形态）→ 应用入口声明（`application.json`；155 旧版没有 app-builder 的 `publish-source` 路由，本次用 `sys_application` + 对应 object_policy_grant 登记联调应用）→ 给目标角色授 ENTRY/PANEL/PROJECTION/COMPONENT 的 USE/ENTER。
2. 数据库：`datagov`（治理业务库）之外，B 需要 `datagov_sync_b`（同步引擎自有库，启动时自动建表）。本次 B 的 `datagov_b` 为 `datagov` 快照，避免碰 A 的活跃库；正式环境仍应共用 A 的已发布治理库并只读。
3. `data-gov-api` 需要的环境：`AUTHORIZATION_PROVIDER=platform`、`PLATFORM_ASSERTION_SECRET`（= 平台 `DATAGOV_ASSERTION_SECRET`）、`PLATFORM_MEMBERS_URL=http://workbench:3000/api/domain-members`、`DATA_SYNC_SERVICE_AUTO_ENABLE=true`、`DATA_SYNC_SERVICE_PUBLIC_BASE_URL=<sync-api 内网地址>:19081`、`DATA_SYNC_SERVICE_PUBLIC_UI_URL=/apps/app-datagov-workbench/sync`、`DATA_SYNC_INTERNAL_TOKEN`（与 sync-engine 相同）、`PLUGIN_RUNTIME_CONTEXT_BASE_URL=<data-gov-api 内网地址>:8080`、`REDIS_URL`。155 旧治理 API 的 `SECRET_KEY` 为默认空值且 `DEBUG=true`，B 的克隆治理 API 用同样设置才可验证它签发的 DataGov 令牌；正式环境应统一配置真实密钥。
4. `sync-engine`（api + worker 两个角色）：`DATA_SYNC_CONTEXT_MODE=host`、`DATA_SYNC_SERVICE_ROLE=api|worker`、`DATA_SYNC_DATABASE_URL=<datagov_sync_b>`、`DATA_SYNC_SOURCE_DATABASE_URL=<治理库>`、`DATA_SYNC_INTERNAL_TOKEN`、`MAIN_BACKEND_API_BASE` 与 `HOST_PLATFORM_API_BASE=<data-gov-api>/api/v1`、`PUBLIC_BASE_URL`、`PUBLIC_UI_URL`、`REDIS_URL`。**API 健康不等于 Worker 消费；必须同时起 worker 角色。**
5. 浏览器入口：B 的独立同源代理 `/gewu-b/` → `<B data-gov-api>:8080/api/`（只在本次 155 联调，用 `gewu.dataSync.apiBase` 配置）；正式环境走平台网关已有 `/apps/app-datagov-workbench/api`。测试环境没有已发布的同步 API 代理时，可在浏览器 localStorage 设置 `gewu.dataSync.apiBase` 指向 B 的代理（不写死到源码）。

> 155 联调现状：线上登记的面板 module 已把默认 `DEFAULT_API_BASE` 指向同机 `http://<155-host>:13080/gewu-b`（只改 155 数据库记录，不改仓库源码；仓库默认仍是 `/apps/app-datagov-workbench/api`）。打开 `http://<155-host>:3000/#/applications/app-gewu-data-sync`（需有平台登录态的 admin）即可直接看到 B 面板与夹具批次，无需再手工设置 localStorage。演练用的 B 资源 id：panel `gewu-data-sync`、projection `gewu-data-sync-state`、component `domain-component:32b5d889-fc93-446f-b6f8-94987a222182`（域组件 r2）和联调应用 `app-gewu-data-sync`；A 的 `app-28a3cd57-3738-44aa-9371-0c011feb9749` 格物应用未改。

### 6.7 第二轮补充验证（2026-12-19 晚）

- 新增代理鉴权回归测试 `services/data-gov-api/backend/tests/unit/test_plugin_api_proxy_auth.py`：在 B 的 `data-gov-api` 镜像内（155）运行 **4 passed** — 覆盖「无权限项目在转发前被 404 拒绝、有权限项目才转发、无登录 401、POST body 的 project_id 也被校验」。`data-gov-api` 全量测试：25 passed / 5 failed；5 个失败均为既有环境问题（starlette TestClient 版本不接收 `app=` 关键字；`test_platform_ontology_pull::test_token_cache_expires` 期望空缓存但得到旧值），与本次代理改动无关（失败用例都不 import `plugin_api_proxy`）。
- 浏览器实页补充验证：状态筛选「已取消」→ 显示「没有符合筛选条件的记录」，夹具从 DOM 消失；浏览器刷新 → 重新拉取并恢复 3 条夹具（`标准同步记录3`），说明列表刷新回读依赖服务端数据而非前端缓存。
- **只读窗口默认拦截写入**：`panel.mjs` 的 ops 现在默认处于只读窗口——非 `GET/HEAD/OPTIONS` 请求在 `fetch` 前即被拒绝（仅放行只读预检用 POST：`/v1/application/onn-sync-runs/preflight`、`/v1/application/releases/preflight`、`/v1/application/targets/{id}/structure-preflight`），要打开写入必须在该浏览器显式设置 `localStorage["gewu.dataSync.writes"]="on"`（只应在有发布回执、获批隔离目标的窗口使用）。155 实页点击夹具批次的「删除」并确认后：页面出现「当前处于只读联调窗口，写入未开启…」，网络记录中**没有任何非 GET 请求**发出，刷新后 3 条夹具仍在。线上面板已更新为 r3（同时保留 `DEFAULT_API_BASE` 指向联调 B 代理）。
- **批次详情深链回读**：域组件启动时从平台 hash 路由读取 `batch_id`（或 `run`）初始 query 并注入 memory router；地址 `#/applications/app-gewu-data-sync/data-sync?batch_id=1` 直接展开该批次的「同步详情」抽屉，浏览器刷新后仍保持打开。155 实测两次加载都看到 `B-FIXTURE-0001` 的「同步详情」，无网络错误。域组件已升到 **r3**。
- 只读闸门加入后复验：发起同步概览 →「开始数据发布」→「下一步」的 `POST /v1/application/onn-sync-runs/preflight` 仍在白名单内，服务端 409 正常返回并展示「目标系统连接测试未通过…」阻断文案；闸门只拦写操作，不误伤只读预检。另在 155 上重新跑了 5 个 B 单测仍全部通过。
- 写入开关 opt-in 实测（只在 B 隔离夹具库）：浏览器显式设置 `gewu.dataSync.writes="on"` 后，点夹具批次 `B-FIXTURE-0003` 的「删除」并确认 → 发出 `DELETE /v1/application/releases/3?project_id=1`，提示「同步记录已删除」，列表剩 2 条（`B-FIXTURE-0001` / `0002`）；随后重跑夹具 SQL 恢复 `B-FIXTURE-0003`（新 id 6），列表回到 3 条。只读默认与显式写入窗口两个方向都工作；未触碰真实目标/数据。

## 7. 交给 A/平台登记的具名读法与操作建议清单

以下为面板当前实际调用后端的逻辑分组（等价端点见 `services/sync-engine/backend/app/main.py` 与 `services/data-gov-api/backend/app/api/data_sync_runs.py`）。建议平台按此登记读函数/动作（或由 A 确认走哪种服务适配通道），页面/智能体随后共用同一组操作与权限，不再需要 B 的 ops 桥：

| 建议名 | 类型 | 等价实现 | 输入 | 输出/语义 |
| --- | --- | --- | --- | --- |
| `gewu.sync.batches.list` | 读 | `GET /api/v1/data-sync/runs`（`active-summary` / `releases`） | `project_id`、`status?`、`page?`、`page_size?` | 只读批次摘要（状态、目标摘要、计数、错误类别） |
| `gewu.sync.batches.detail` | 读 | `GET /api/v1/application/releases/{batch_id}` | `project_id`、`batch_id` | 批次主记录 + 任务 + 计数（不含凭据/原始日志） |
| `gewu.sync.batches.progress` / `tasks` | 读 | `GET .../releases/{batch_id}/progress`、`/tasks` | `project_id`、`batch_id` | 阶段与任务进度、可重试性 |
| `gewu.sync.batches.failures` | 读 | `GET .../releases/{batch_id}/row-problems`、`/identity-conflicts` | `project_id`、`batch_id`、分页 | 脱敏失败原因与受权定位引用 |
| `gewu.sync.targets.list` | 读 | `GET /api/v1/application/targets` | `project_id` | 目标引用、类型、连接/资格状态 |
| `gewu.sync.targets.structurePreflight` | 读 | `GET .../targets/{target_id}/structure-preflight` | `project_id`、`target_id`、`refresh?` | 结构资格 ready/blocked 与定位信息 |
| `gewu.sync.overview` | 读 | `GET /api/v1/application/overview` | `project_id` | 目标/发布概览与统计 |
| `gewu.sync.releaseVersions` | 读（A 侧） | `GET /v1/ontology/` + `/v1/ontology/{model_id}/release-candidates` | `project_id` | 只列已发布/被取代的正式版本及可信回执引用 |
| `gewu.sync.publishDiff` | 读（A 侧） | `GET /api/v1/application/releases/publish-diff` | `project_id` | 模型变动对目标的影响 |
| `gewu.sync.releases.preflight` | 读-校验 | `POST /api/v1/application/onn-sync-runs/preflight`、`POST /api/v1/application/releases/preflight` | `project_id`、`target_id(s)`、`release_candidate_id`、范围选择 | 返回 blockers（资格/版本/结构/连接）、影响与范围摘要；**不执行写入** |
| `gewu.sync.targets.create` / `.update` / `.test` / `.remove` | 写（目标配置） | `POST/PUT/DELETE /api/v1/application/targets...`、`POST .../targets/{id}/test` | 目标配置（凭据只经平台托管） | 目标引用/连接测试结果；不搬业务数据 |
| `gewu.sync.releases.create` | 写（业务） | `POST /api/v1/application/releases`、`POST /api/v1/application/onn-sync-runs` | 可信发布回执、冻结计划、目标、范围、确认标识 | 新建/排队批次；**必须校验已发布状态 + 计划摘要 + 目标资格并二次确认** |
| `gewu.sync.releases.run` / `.retry` / `.cancel` / `.pause` / `.resume` | 写（业务） | `POST .../releases/{batch_id}/run\\|retry\\|cancel\\|pause\\|resume` | `project_id`、`batch_id`、确认/原因 | 批次状态迁移；取消/重试须幂等且可由执行身份完成 |
| `gewu.sync.releases.deleteRecord` | 写（记录） | `DELETE /api/v1/application/releases/{batch_id}` | `project_id`、`batch_id` | 仅清理执行记录，不等于撤销已写目标数据 |
| `gewu.sync.targets.materialize` | 平台能力（必须由平台 DataAdapter 提供） | 当前 **不存在**（显式物化 / 迁移指令） | 明确点名的类/关系/属性与目标引用 | 幂等只增（建表/补可空列/中间表）；禁裸 SQL/扫库删列 |
| `gewu.sync.objects.batchUpsert` / `relations.upsertEdges` / `objects.batchDelete` | 平台能力（必须由平台 DataAdapter 提供） | 当前 **不存在** | 已映射主键/正式端点/显式删除授权与范围 | 批量写入，按主键/端点幂等；回执可对账；删除需显式授权证据 |
| `gewu.sync.schedules.list/create/enable/disable/runNow` | 写（S4，平台调度） | 平台 Trigger/调度适配器（当前同步引擎只有自有 `execution_schedules`） | 已发布计划引用、目标、范围、cron、执行身份 | 关闭页面后按登记执行身份触发；依赖平台调度授权 |
