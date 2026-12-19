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
