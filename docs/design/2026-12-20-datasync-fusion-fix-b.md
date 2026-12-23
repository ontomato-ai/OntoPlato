# 格物 · 数据同步（B）在 feature-datagov-fusion-fix 上的对齐与交付

2026-12-20。依据《格物融合进度与数据同步分工》《融合方案新旧版本对比分析》《DataGov × OntoPlato 融合方案设计（评审批注版）》《业务库表结构物化与数据同步落库方案说明》《格物内置应用总体设计（讨论稿）》重读后的 B 实施方案。

## 1. 方案要点（对 B 的约束）

- **格物是 OntoPlato 内置应用**：平台维护正式类/属性/关系与已采纳知识；格物保留取证、工作稿、检查结果、建议与执行批次。页面、智能体与无人值守任务共用**同一套登记操作/权限/确认**。
- **三件事必须分开**：采纳模型修改、配置来源映射、执行数据同步。B 只做第三件：**从已发布结果开始**，消费正式版本、可信发布回执、冻结计划与语义快照；不自行补签、发布或豁免。
- **B 负责**：只读批次、详情、进度、失败定位；选择已发布版本、目标资格/结构预检、范围与影响预览、执行确认；目标引用、执行、回执、取消/重试/续跑、对账、审计；缺平台能力时列缺口并阻断，不私接目标库。
- **落库红线**：连接与凭据归平台；目标写入必须走本体服务的 `DataAdapter` 数据接入（显式物化、按主键批量 upsert、关系边、批量删除），sync-engine 只做上游抽取/清洗/转换；不建 `_datagov_*` 账本表、不强推 `object_id`、不扫库删表删列。
- **当前阶段边界**：没有可信发布回执与获批隔离目标时不开真实写入。用只读与拒绝路径验收；写入需显式窗口与确认。

## 2. 分支更正：以 feature-datagov-fusion-fix 为准

- 远端确实存在 `feature-datagov-fusion-fix` @ `7b656109`（提交 `feat: integrate native governance workbench`，2026-12-19 18:49）。它的 merge-base 是 `9e73975b`（12-16），比之前用的 `feature-datagov-fusion@1b00dcc0` 少了 96 个后续提交；两者不是同一基线。
- 该分支把格物工作台做成**原生面板**：
  - `applications/data-governance/application.json`：入口 `/applications/app-datagov-workbench` → 面板 `datagov-workbench-native`；
  - `panels/datagov-workbench-native`：左导航（本体模型/数据源/问数语义/数据同步/对象详情/建模/质量/会话），各自通过投影槽位嵌入独立面板；
  - 其中「数据同步」槽位已指向 `panelId: datagov-data-sync`（`datagov-workbench-native/panel.json` members.sync），但 `panels/datagov-data-sync` 当时仍是 **iframe 跳 `/apps/app-datagov-workbench/sync/start` 的占位**；
  - `component-package/modeling/` 已把原版建模 UI 迁成域组件 `domain-component:71288792-...`（平台投影读 + 具名操作）；其他面板（数据源/问数语义/质量/对象详情等）是手写原生 panel。
- 因此 B 的落点很明确：**把 `datagov-data-sync` 从 iframe 占位换成原生同步域组件面板**，不动 A 的 `application.json`、`datagov-workbench-native` 与组件总清单。`datagov-workbench-native` 的 sync 槽位无需改，A 的原生工作台自动挂上 B 的面板。

## 3. 本轮 B 交付物（已迁到 fix 分支）

从上一轮 B 分支（`feature/gewu-data-sync-b`）移植并按 fix 分支结构落位：

| 文件 | 作用 |
| --- | --- |
| `applications/data-governance/component-package/sync/` | 域组件源码与构建：`src/entry.js` 把原版 `SyncRunsV2`/`StartSyncV2`/`SyncWizardV2(data)` + CSS 编成单模块嵌套 Vue 应用（memory router；无 iframe）；`src/request-bridge.js` 把原 `@/utils/request` 转到面板 ops；`component.mjs` 为产物（1.5 MB，仅 `vue` 外部 import，无 fetch/XHR/api 直连）。复用原版组件、CSS、事件与提示口径 |
| `applications/data-governance/panels/datagov-data-sync/` | 原生同步面板：`panel.json` 绑定投影 `datagov-data-sync-state`；`panel.html` 只有 `<projection slot="sync">`；`panel.mjs` 负责 `tk → /api/datagov-session` 会话交换、域项目解析、同源治理代理请求与 ops 提供；默认只读窗口，非 GET 写入在 fetch 前被拒绝，只有显式 `localStorage["gewu.dataSync.writes"]="on"` 的获批窗口才放行；只读预检 POST 白名单内 |
| `applications/data-governance/projections/datagov-data-sync-state.json` | `componentId = domain-component:32b5d889-fc93-446f-b6f8-94987a222182`（与构件声明一致），`data/inputs/outputs/operations` 为空（目前不依赖平台读法，见缺口） |
| `scripts/gewu-data-sync-bridge.node-test.mjs` | 5 个单测：查询串/错误口径；bundle 无直连 API；组件/投影/面板/workbench 槽位一致（断言 `datagov-data-sync` 不是 iframe）；只读默认窗口与预检白名单 |
| `services/data-gov-api/backend/app/middleware/plugin_api_proxy.py` + `tests/unit/test_plugin_api_proxy_auth.py` | 修复同步代理「只验登录、不验项目」越权：转发前 `verify_project_access(project_id, user, db)`；无权限/不存在项目 404、无登录 401。4 个回归测试覆盖 GET/POST body/no-auth/allow |
| `services/sync-engine/README.md`、`backend/tests/test_record_progress.py` | 对齐 `data-sync-plan/v1` 契约字面量；补 `released` 字段，修复分支既有测试漂移 |

提交：`cb65d725`（B 在 `feature/gewu-data-sync-b-fix` 分支上，基于 `feature-datagov-fusion-fix@7b656109`）。

## 4. 数据路径与只读/写入闸门

```text
SyncRunsV2 / StartSyncV2 / SyncWizardV2 (原版 Vue，域组件内嵌)
   └─ 原 @/utils/request → src/request-bridge.js → inject('gewu.dataSync.ops.v1')
        └─ panel.mjs ops：ensureSession（POST /api/datagov-session，tk=平台 data_agent_token）
             ├─ 只读：GET /v1/data-sync/runs、/v1/application/releases...、/v1/ontology/... 
             ├─ 只读预检：POST /v1/application/onn-sync-runs/preflight、/releases/preflight、/targets/{id}/structure-preflight
             └─ 写：除显式窗口外全部在浏览器侧拒绝（不发请求）
                  → 同源代理 /apps/app-datagov-workbench/api → data-gov-api → sync-engine
```

- 域项目由服务端 `/api/datagov-session` 的 `projectId` 决定；旧平台响应无 projectId 时读授权项目列表兜底（仅取当前登录用户可见的第一项），**不提供用户项目选择器**。
- 批次详情深链：从平台 hash 路由读 `batch_id`/`run` 初始 query 注入 memory router，`#/applications/app-gewu-data-sync/data-sync?batch_id=1` 刷新后仍打开同一批次抽屉。
- 155 联调时面板 `DEFAULT_API_BASE` 在数据库记录里指向同机 13080 的 B 代理（仓库源码默认仍是 `/apps/app-datagov-workbench/api`）；可用 `localStorage["gewu.dataSync.apiBase"]` 覆盖。

## 5. 155 上的验证与环境（B 隔离栈，不动 A）

- B 自有源目录 `/data/gewu-b-fix-src`（clean fix 基线 + B 提交）、独立库 `datagov_b` / `datagov_sync_b`、独立容器 `gewu-b-datagov-api`/`gewu-b-sync-api`/`gewu-b-sync-worker`/`gewu-b-gateway`（host 13080）。A 的 `/data/ontoplato-fusion` 与 `ontoplato-fusion-*` 未改。
- 155 产品库登记：`datagov-data-sync` 面板由占位 r14 更新为 **r15**（原生组件面板，投影 `datagov-data-sync-state` r1）；给管理员策略补 `datagov-data-sync` / `datagov-data-sync-state` / 域组件 USE；把 B 联调应用 `app-gewu-data-sync` 的入口 panelId 指向 `datagov-data-sync`（入口 id 仍 `gewu-data-sync`，ENTRY 授权不变）。A 的 `app-28a3cd57-...`、`gewu-modeling` 及其投影/域组件未改。
- **原生工作台联调**（已获用户授权可改 A 配合项）：在 155 登记了 fix 分支的 `datagov-workbench-native` 面板及此前 155 缺少的 `datagov-ontology-catalog`、`datagov-ontology-relation-graph` 投影，给管理员策略补了 `datagov-*` 面板/投影的 USE；把 B 联调应用 `app-gewu-data-sync` 的入口改指向 `datagov-workbench-native`（路径 `/applications/app-gewu-data-sync`）。均未覆盖 A 的 `app-28a3...` 与其 `gewu-modeling` 资源。实测打开该联调应用即渲染原生格物工作台（左导航：格物 / 本体模型 / 平台本体 / 数据源 / 问数语义 / 数据同步 …、中栏会话、右栏资源区），点击左导航「数据同步」后右栏出现的是 **B 的新 `datagov-data-sync` 原生面板**（原版同步任务列表、夹具批次、无 iframe），证明 sync 槽位→`datagov-data-sync`→`datagov-data-sync-state` 投影→域组件→原版 Vue 组件整条链在固定分支上跑通。
- 155 上重建的 fix 分支 B 镜像（data-gov-api / sync-engine）已核对：`151 passed`（契约 4 文件）、代理鉴权 `4 passed`、B 单测 `5 passed`，`data-gov-api` 全量仍为 25 passed / 5 既有环境失败。API 复测：跨项目 404、无令牌 401、自有项目 200。
- 仍只有 **只读夹具**：`B-FIXTURE-0001..0003`（明确标注夹具、无 `release_jobs` 不触发 Worker），目标为不可达的 `placeholder.example` 占位；**未做真实发布或真实目标写入**。

## 6. 待补：后续 B 工作顺序

1. 在 155 用 B 隔离栈跑契约/单测：4 个契约测试文件（151 passed 基线）、B 单测 5、代理鉴权 4；重建 fix 分支的 B 镜像后复跑。
2. ~~把原生 `datagov-workbench-native` 在 155 的 B 联调应用里完整注册~~（已完成，见第 5、8 节）；后续可由 A 把该注册结果收进正式格物应用，并处理 `datagov-ontology:ProjectionCanvas/RelationGraph` 组件包等依赖的长期登记脚本。
3. S2 正向：等 A 交付 `published` 版本 + 可信回执/语义快照；用真实 `release_candidate_id` 走 `SyncWizardV2` 的目标资格、范围/影响、确认；无资格继续明确阻断。
4. S3：等平台补 `DataAdapter` 显式物化/批量 upsert/关系边/批量删除 API 与获批隔离目标；sync-engine 目标写入切平台通道；验证幂等、回执、取消/重试/续跑、对账。
5. S4：平台调度适配器与登记执行身份；脱离浏览器运行。
6. 所有合规偏差与缺口见第 7 节。

## 7. 复用的能力与仍缺的平台能力（证据来自 fix 分支 + 155）

- **可复用**：sync-engine 计划校验/执行/租约/回执/失败记账（`publication/contracts.py` 校验 `release_candidate_status`、`release_commit_*`/hash、`plan_checksum`、`semantic_snapshot_checksum`、`target_eligibility` 等）；data-gov-api 会话桥与插件代理；原版同步 Vue 组件/CSS/口径。
- **平台类型表 49 个类型无同步读法/具名操作** — 投影 `data` 只能绑平台类型读法，故本版以域组件 + 注入 ops 读取（仅走同源授权代理）。要完全合规需平台/能力属主补同步对象类型读法或确认服务适配通道。
- **`DataAdapter.java` 仅有读 DSL 与沙箱 Action 写**：无 materialize / 批量 upsert / 批量删除 / 关系边 API（controller 无对应 REST）→ S3 阻塞，按红线不私接目标库。
- **无同步调度适配器与登记执行身份**（sync-engine `execution_schedules` 是自身表）→ S4 阻塞。
- **A 侧尚无正式发布结果**：155 `datagov` 的 `ontology_release_candidates=0`、`ontology_versions=0`、`release_batches=0` → S2 正向阻塞。
- **无获批隔离目标** → S3 写入验收阻塞（155 只有不可达占位目标）。
- **已知权限/合规偏差**：当前 panel module 的 `fetch` 会话交换与同源代理调用会触发新版 `checkAuthoringDirectApiCalls` 的 panel 检查；fix 分支上 A 的其他原生面板也仍是相同会话桥方式，本版据此对齐、定位为联调可运行版本；彻底合规需平台补同步读法/操作。

## 8. 155 验证明细（2026-12-20）

| 验证 | 结果 |
| --- | --- |
| B 端口 `datagov-data-sync` 注册 | r14 → **r15** 原生面板；投影 `datagov-data-sync-state` r1 创建；管理员（策略 014）补 USE |
| 155 实页（B 联调应用，已切到原生 `datagov-workbench-native`） | 打开 `#/applications/app-gewu-data-sync` 渲染格物原生工作台；点击左导航「数据同步」后右栏显示我们的 `datagov-data-sync` 原版同步 UI（非 iframe；无 `<iframe>`）：3 条夹具、状态/空态、详情抽屉、发起同步/向导预检 409 阻断均与旧版一致 |
| B 单测（本地及 155 node:18） | 5 passed（含「datagov-data-sync 面板不再 iframe」断言） |
| repo-layout | 5 passed |
| 代理越权修复 | 4 个新回归测试通过（随后 fix 分支 B 镜像复跑） |
| 契约测试（fix 分支 B 镜像） | 151 passed（4 个文件，1.39s） |
| 代理鉴权测试（fix 分支 B 镜像） | 4 passed；`data-gov-api` 全量 25 passed / 5 既有环境失败 |
| B 单测（155 node:18） | 5 passed |

## 9. 同步上游更新\n

- 2026-12-20 下午 A 又推送 87cd8756、2a4b26cd（native ontology modeling / release checks，仅改动 \component-package/modeling\ 与 \projections/gewu-modeling-session.json\）。B 分支已 merge 到最新 \origin/feature-datagov-fusion-fix@2a4b26cd\（merge commit \5cb944b4\），冲突为 0；B 单测与 repo-layout 复跑通过。
