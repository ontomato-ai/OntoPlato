# 格物内置应用拆解清单

依据仓库的 [应用拆解指南](../../../../../skills/zh/ontoplato-app-builder/references/app-standard/guide.md)、[页面清单](../../../../../skills/zh/ontoplato-app-builder/references/app-standard/references/decomposition.md) 和 [面板标准 2.1、3.1](../../../../../skills/zh/ontoplato-panel-builder/references/standard.md)。

## 入口与准入

| 应用 / 入口 | 菜单 | 入口面板 | 准入 | 默认智能体 |
| --- | --- | --- | --- | --- |
| app-datagov-workbench / datagov-workbench-main（/#/metron） | 格物 | builtin-product-datagov-workbench | 沿用应用入口策略、成员使用授权以及项目数据权限 | gewu-modeling |

一个入口，不另开 iframe 或第二个应用。组件负责原生 Vue 的呈现与交互。面板按成员放置投影、连接状态和分派操作。无独立排布、状态或路由需求的确认窗不用另建面板。数据同步有独立的批次、目标和同步模型选择状态，仍嵌入既有子面板。

## 页面一：格物工作台

左栏导航与历史，中栏当前建模会话，右栏按 workspace 切换本体、数据源、同步。下面组件名省略 Gewu 前缀，投影名省略“格物 · ”。按实际注册的操作名查阅 [投影定义](../../../../../packages/builtin-panels/governance/datagov-workbench/projections.json)，不要通过标题拼操作 ID。

| 成员 / 投影 | SDK 组件 | 数据、参数与配置 | 输入、输出和操作 |
| --- | --- | --- | --- |
| modeling / 本体建模 | ModelingWorkbench | 智能体候选、会话消息、项目来源摘要、工作稿上下文 | sessionTarget、agentTarget、workspace；发送、停止、回答、结构化建模写入与直映提案。保留建模 Skill 引用的 modeling.* 路径 |
| history / 建模会话列表 | SessionList | AgentSession.tasks，按用户来源、格物标题前缀取 50 条 | 切换会话、归档、恢复；变更会话目标由当前会话核对 |
| sources / 数据源与表结构 | SourceBrowser | 授权项目、来源 ID、表名和 schema | 预览、接入表单、范围调整、定位变更、从指定来源打开向导 |
| graph / 本体树与图谱 | OntologyGraph | 当前工作稿或直映预览、布局与锁定状态 | graphView；输出 selectedNode / selectedEdge（DataGov 技术键字符串）；结构编辑、定位、布局 |
| report / 建模诊断报告 | ModelingReport | 当前本体覆盖率及质量报告 | 查看诊断、定位检查项 |
| changes / 数据源变更中心 | SourceChanges | 项目变更、变更 ID、影响范围 | 预览后按授权处理，回到源表或检查 |
| checks / 治理与发布检查 | GovernanceChecks | 本体待办、风险、检查结果 | checksOpen、checkTab；刷新、问题处置、进入版本页 |
| versions / 本体版本与候选 | Release | view=versions；生命周期、候选、校验快照、历史 | 最新已固化版本有身份变更时，先预览影响范围，再经业务和平台两次确认登记重建；不在此处写目标库 |
| publish / 本体发布确认 | Release | view=publish；下一版本、交付目标 | 版本表单与显式提交；发布成功后可切换到同步子面板，不自动发起同步 |
| waiver / 风险豁免 | Release | view=waiver；候选、快照、风险项 | 查看、申请、撤销 |
| diff / 本体版本差异 | Release | view=diff；工作稿与选中版本 | 只读差异对比 |
| locks / 本体锁定管理 | OntologyLocks | 本体 ID、选中目标及已锁范围 | 查看、确认锁定或解锁 |
| canvas / 手动建模画布 | ManualCanvas | 当前项目、本体与表范围、映射、组合和样本 | 预览、规则编辑、草稿、离开确认 |
| wizard / 直映建模向导 | MappingWizard | 源 ID、选中表、匹配策略和直映结果 | 检查来源、确认或转手动建模 |
| syncPanel / 嵌入面板 | 见下表 | 本体工作区内的独立面板 | 不复制同步读法和操作 |

公开状态：workspace 与 graphView 可随链接恢复；checkTab、checksOpen 不写入地址。表单草稿、文件句柄、图谱引用不进地址。原生控件间的临时界面上下文由具名作用域插槽传递，不把上下文当作持久化配置。各成员只能按面板声明使用对应的读法和操作；列表、预览或切换标签不应自动执行提交。

## 页面二：数据同步子面板

同步前核对项目、本体发布候选、目标库与物理空间。发布命名空间与身份重建空间是不同字段；离线部署必须从治理服务按同步项目的实际命名空间取得已发布血缘和语义，不能自行修改快照。外部数据库扫描仍需同步执行端能够访问治理服务的来源行接口。预检成功不代表写入成功，验收应分别核对源行、目标对象与关系记录。

| 面板 | 成员 / 投影 | SDK 组件 | 数据与联动 |
| --- | --- | --- | --- |
| builtin-product-gewu-data-sync | sync / 数据同步任务 | GewuDataSync | 批次、目标、模型与向导；复用派发及编排记录，按全项目回执读取任务状态指标。打开不启动同步 |
| 同上 | api / API 源 | GewuSyncApiSources | 来源绑定、增量认证、策略和派发 |
| 同上 | flows / 同步编排 | GewuSyncFlows | 插件、执行器、流程和脚本版本、运行记录 |
| 同上 | tools / 数据工具 | GewuSyncTools | 命名空间、结构、问数语义、MQL 预览与导出历史 |

详见[同步成员与能力归属](../../sync/README.md)。

## 前置建项和边界

- 事实：沿用 DataGov 项目与工作稿、既有平台会话、同步模型和任务；不建影子业务表，不拿目录 revision 作业务版本。
- 会话：每轮从活动项目的 readOntologyModel 核对 current_ontology，和右侧图谱共用项目、本体校验与统计来源；新会话不意味着新本体。手动画布的草稿读写仅在 canvas 成员，平台元模型不作为格物数据源。
- 能力：复用已登记的 PlatformOperation 和已有读法。各业务操作只归一个成员，涉及正式写入的路径不因本次拆分自动放开。直映预览、保存隔离草稿与发布是不同操作。
- 治理：入口、面板与投影使用权限、项目/目标数据操作授权分别核验，界面显隐不代替授权。文件选择和秘密字段不交给智能体。
- 专用界面：复用原数据治理 Vue、图谱和画布，不用通用表格仿制拖线、联动、版本对照。SDK 入口为运行时插槽提供类型，实际视图在 builtin/views。它们需要工作台上下文，不是独立应用入口。
- 余项：会话控制器仍协调多块数据加载，部分原版表单开关、画布筛选尚未成为公开状态。同步向导未在本次改造中重写。全链路真实写入和跨角色授权需要独立验收。

## 回归

从仓库根目录执行：

```sh
node applications/data-governance/component-package/modeling/builtin/build-sdk-entry.mjs
npm run check:builtin-catalog
node --test applications/data-governance/component-package/modeling/builtin/decomposition.node-test.mjs applications/data-governance/component-package/sync/builtin.node-test.mjs
```

SDK、内置目录、工作台面板必须成套交付；只更新目录会使新成员在旧 SDK 中找不到组件。
