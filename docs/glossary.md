# OntoPlato Bilingual Terminology Glossary (中英术语表)

This glossary is the canonical Chinese ↔ English terminology reference for `docs/zh/` and `docs/en/`.

## Maintenance rules

1. **Match the English product UI first**: Every UI navigation path, page title, tab, and button in `docs/en/` must use the exact string shown in the English interface so readers can find the same control in the product.
2. **Authoritative UI locale sources**:
   - `packages/data-engine-core/conf-defaults/lang/en.json` (and `zh-CN.json`)
   - `packages/data-engine-core/src/main/resources/applications/*.json` (built-in application and menu entry names)
   - `packages/data-engine-core/src/main/resources/applications/` & `packages/workbench-server/src/i18n/locales/en.ts`
   - `packages/platform-core/src/locales/base/en.ts` & `overrides/en.ts`
   - `packages/platform-core/src/locales/base/platform-schedules-en.ts` & `packages/contracts/resources/schedule-run-lang/en.json`
   - `packages/platform-core/src/ontology-i18n/locales/en.ts`
   - `packages/platform-admin/src/locales/en.ts` & `shared/en.ts`
   - `packages/builtin-panels/*/*/panel.json`
3. **Terms without a UI label**: When a concept has no direct English UI string, mark its source as `Docs convention` below and reuse that wording consistently across all English docs.

## 1. Navigation and Built-in Applications

| 中文 | English (canonical) | Source | Usage notes |
| --- | --- | --- | --- |
| 运行耗时 | Performance | `platform-core` (`base/en.ts`, `base/zh-CN.ts`, `assistant.detailPerformance`) | Persisted runtime timing entry in the conversation process. |
| 个人工作台 | Personal workspace | `workbench-server` (`builtins.ts`), `builtin-panels` (`workspace/personal-workspace/panel.json`) | Default landing page (`/home`). |
| Taxis | Taxis | `applications/taxis.json` | Built-in application. |
| 开通 Taxis | Enable Taxis | `apps/workbench/web/src/taxis/text.ts` | Domain administrator. |
| 工作委派 | Assignments | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 项目会话 | Project chat | `apps/workbench/web/src/taxis/text.ts` | Private project conversations. |
| Taxis 项目指令 | Taxis project assistant | `packages/workbench-server/src/services/assistant/preset-definitions.ts` | Built-in project agent. |
| 本地快捷指令 | Local shortcuts | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 核对并办理 | Review action | `apps/workbench/web/src/taxis/text.ts` | Open a confirmation form. |
| 查看并验收 | Inspect and review | `apps/workbench/web/src/taxis/text.ts` | Assigned reviewer. |
| 修改成果 | Revise deliverable | `apps/workbench/web/src/taxis/text.ts` | Returned work. |
| 查看凭据 | View source | `apps/workbench/web/src/taxis/text.ts` | Business evidence. |
| 请助手起草 | Draft with assistant | `apps/workbench/web/src/taxis/text.ts` | Taxis manual assignment. |
| 生成草稿 | Generate draft | `apps/workbench/web/src/taxis/text.ts` | Private suggestion. |
| 确认提交 | Confirm and submit | `apps/workbench/web/src/taxis/text.ts` | Submit for independent review. |
| 创建项目 | Create project | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 目标类型 | Goal type | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 达成判据 | Success criterion | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 交付验收完成 | Accepted delivery | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 业务证据达成 | Business evidence | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 逾期策略 | Deadline policy | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 允许迟达并标记 | Allow and flag late completion | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 逾期视为未达 | Missed if late | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 目标与证据 | Goals and evidence | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 定义期次 | Define period | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 登记贡献 | Record contribution | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 评估目标 | Evaluate goal | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 修订目标 | Revise goal | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 下次复查 | Next review | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 协调 | Coordination | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 待核实的外部操作 | External operations to verify | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 业务操作 | Business operation | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 复查期限 | Review deadline | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 核实结果 | Verify outcome | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 登记核实结果 | Record outcome | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 外部操作核实记录 | External operation decisions | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 授权重试 | Authorize retry | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 继续核实 | Keep pending | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 组织成员 | Members | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 技术详情 | Technical details | `apps/workbench/web/src/taxis/text.ts` | Taxis project identifiers. |
| 工作图 | Work graph | `apps/workbench/web/src/taxis/text.ts` | Taxis. |
| 执行适配器 | Execution adapters | `applications/settings.json` | System settings, Connections. |
| 新增适配器 | Add adapter | `apps/workbench/web/src/taxis/text.ts` | Taxis external instances. |
| 登记资源 | Register resource | `apps/workbench/web/src/taxis/text.ts` | Resources and project grants. |
| 绑定执行器 | Bind adapter | `apps/workbench/web/src/taxis/text.ts` | Taxis member settings. |
| 默认执行方式 | Default execution | `apps/workbench/web/src/taxis/text.ts` | Taxis member default. |
| 保存工作图 | Save work graph | `apps/workbench/web/src/taxis/text.ts` | Taxis draft editor. |
| 节点执行方式 | Node execution | `apps/workbench/web/src/taxis/text.ts` | Taxis work assignment override. |
| 应用广场 | Application gallery | `builtin-panels` (`workspace/application-gallery/panel.json`) | Sentence case in UI (`gallery`, not `Gallery`). |
| 稷下 | Stoa | `apps/workbench/web/src/edition/ProductApplicationIdentity.vue` | Product identity of the Agent platform; distinct from the Data Agent named 探微. |
| 智能体平台 | Agent Platform | `platform-core` (`base/en.ts`: `app.name`), `conf-defaults/lang/en.json` | Main conversation workspace. |
| 仪表盘（看板） | Dashboards | `workbench-server` (`builtins.ts`) | Singular: `dashboard`. |
| 任务触发 | Task triggers | `applications/ontology.json`, `platform-core` (`base/platform-schedules-en.ts`, `base/en.ts`) | Unified replacement for legacy schedules and write tasks. |
| 对象浏览器 | Object browser | `applications/browser.json`, `platform-core` (`base/en.ts`) | Entry `/browser/data`. |
| 智能体构建 | Agent Builder | `platform-core` (`base/en.ts`: `agentBuilder`) | Sidebar entry for configuring agents. |
| 在智能体下拉框中显示 | Show in agent selector | `workbench-server` (`en.ts`, `zh-CN.ts`: `panels.agentForm.showInAgentPicker`) | Agent definition setting for the Agent platform selector. |
| 应用构建 | App builder | `workbench-server` (`builtins.ts`), `platform-core` (`base/en.ts`: `appBuilder.title`) | Sentence case in UI. |
| 本体管理器 | Ontology manager | `applications/ontology.json`, `platform-core` (`base/en.ts`) | Four-layer semantic & governance console. |
| 模型分层 | Model layer | `builtin-panels` (`ontology/ontology-graph/panel.json`) | Model browsing scope; independent of permissions. |
| 业务模型 | Business model | `builtin-panels` (`ontology/ontology-graph/panel.json`) | Model browsing scope; independent of permissions. |
| 知识模型 | Knowledge model | `builtin-panels` (`ontology/ontology-graph/panel.json`) | Model browsing scope; independent of permissions. |
| 质量诊断 | Quality diagnosis | `workbench-server` (`builtins.ts`), `platform-core` (`base/en.ts`) | Built-in diagnostics app (`/ops`). |
| 权限管理 | Permissions | `applications/permissions.json` | Domain identity, roles, policies, and organization. |
| 系统设置 | System settings | `applications/settings.json`, `platform-core` (`base/en.ts`) | Domain models, connections, general settings, logs. |
| 超管控制台 | Super Admin Console | `platform-admin` (`en.ts`: `superAdmin.title`) | Platform-level console for `superAdmin` (`#/super-admin`). |

## 2. Ontology Manager Layers and Sections

Source: `packages/data-engine-core/src/main/resources/applications/ontology.json` unless noted otherwise.

| 中文 | English (canonical) | Source | Usage notes |
| --- | --- | --- | --- |
| 事实层 | Facts | `applications/ontology.json` (`groups.facts`) | Layer 1: domain entities, attributes, relations, knowledge. |
| 本体图谱 | Ontology graph | `applications/ontology.json` (`ontology-playground`) | Graph view of classes and relations. |
| 对象类型（类） | Object types | `applications/ontology.json` (`ontology-objects`) | Singular: `object type` / `object class`. |
| 属性 | Attributes | `applications/ontology.json` (`ontology-attributes`) | Singular: `attribute`. (`platform-core` ontology i18n also uses `Properties`; prefer `Attributes` in docs.) |
| 关系类型 | Relation types | `applications/ontology.json` (`ontology-relations`) | Singular: `relation type` / `relationship`. |
| 业务知识 | Business knowledge | `applications/ontology.json` (`business-knowledge`), `platform-core` (`base/en.ts`) | Terminology definitions live here; no separate glossary object. |
| 可视化建模 | Visual modeling | `applications/ontology.json` (`ontology-visual-modeling`) | Visual model authoring view. |
| 能力层 | Capabilities | `applications/ontology.json` (`groups.capabilities`) | Layer 2: metrics, functions, actions, workflows, triggers, skills. |
| 指标视图（指标） | Metric Views / MetricView | `applications/ontology.json` (`ontology-metric-views`), `conf-defaults/lang/en.json` | Use `Metric Views` for the UI menu item; use `MetricView` or `metric view` for the object/API concept. |
| 函数 | Functions / Function | `applications/ontology.json` (`ontology-functions`), `conf-defaults/lang/en.json` | Multi-file Python bundle (`main.py`). |
| 动作 | Actions / Action | `applications/ontology.json` (`ontology-actions`), `conf-defaults/lang/en.json` | Permission-checked write operation on business objects. |
| 工作流 | Workflows / Workflow | `applications/ontology.json` (`ontology-workflows`) | Multi-step process orchestrating actions and roles. |
| 技能 | Skill / Skills | `applications/ontology.json` (`ontology-skills`), `platform-core` (`base/en.ts`: `nav.skills`) | Navigation label under Capabilities is `Skill`; refer to the collection or concept as `Skills` / `skill`. |
| 下载外部 Agent 技能包 | Download external Agent skills | `packages/builtin-panels/ontology/skills-library/panel.json` (`panel.downloadBundle`) | Skills page header action that downloads the current instance's built-in `ontoplato-*` skill bundle by language. |
| 能力图谱 | Capability map | `applications/ontology.json` (`capability-map`) | `platform-core` (`ontology-i18n/locales/en.ts`) also capitalizes as `Capability Map`. |
| 治理层 | Governance | `applications/ontology.json` (`groups.governance`) | Layer 3: shares pages with **Permissions**. |
| 产品层 | Products | `applications/ontology.json` (`groups.products`) | Layer 4: components, projections, panels, applications, agents. |
| 基础组件 | Base components | `applications/ontology.json` (`ontology-components`) | SDK UI building blocks. |
| 投影 | Projections / Projection | `applications/ontology.json` (`use-ontology-projections`) | A base component bound to a read/operation and display config. |
| 面板 | Panels / Panel | `applications/ontology.json` (`use-ontology-panels`) | Layout composing projections or nested panels. |
| 应用 | Applications / Application | `applications/ontology.json` (`use-ontology-applications`) | Mounts panels onto routes, menus, and entry policies. |
| 智能体 | Agents / Agent | `applications/ontology.json` (`ontology-agent-settings`) | Configurable domain or system agents. |

## 3. Permissions, System Settings, Super Admin Console, and Quality Diagnosis

| 中文 | English (canonical) | Source | Usage notes |
| --- | --- | --- | --- |
| 成员 | Members | `applications/permissions.json` (`permissions-members`) | Domain membership list. |
| 角色 | Roles | `applications/permissions.json` (`permissions-roles`) | Role catalog within a domain. |
| 权限策略（策略） | Permission policies | `applications/permissions.json` (`permissions-policies`) | Singular: `permission policy`. |
| 组织架构 | Organization | `applications/permissions.json` (`permissions-organization`) | Organizational tree and positions. |
| 生效权限 | Effective permissions | `platform-core` (`base/en.ts`), `platform-admin` (`en.ts`) | Server-computed final permissions on member detail. |
| 接口权限 / 功能组 | Interface permissions / Function groups | `platform-core` (`base/en.ts`: `effectivePermissionsManagementGroups`) | One of the three policy categories, granted by owner-declared function group (`READ` / `CHANGE`). |
| 入口与对象 | Entry and object permissions | `platform-core` (`base/en.ts`: `effectivePermissionsEntryAndObject`) | Policy category covering app entries, metrics, actions, agents, panels, triggers. |
| 业务数据 / 数据权限 | Data permissions | `platform-core` (`base/en.ts`), `platform-admin` (`en.ts`) | Row filters and column permissions per object type. |
| 全部设为… | Set all to… | `builtin-panels` (`governance/governance-policy-detail/panel.json`: `detail.objectSetAll`) | Bulk tier action on each object-kind group in a policy's **Objects** tab. |
| 清空 | Clear | `builtin-panels` (`governance/governance-policy-detail/panel.json`: `detail.objectClear`) | In the policy **Objects** tab, clears grants only in the current filtered result for that kind. |
| 只看已给的 | Granted only | `builtin-panels` (`governance/governance-policy-detail/panel.json`: `detail.onlyGranted`) | Checkbox filtering the policy **Objects** tab to existing grants. |
| 全选当前结果 | Select all current results | `apps-sdk` (`src/base/PickerDialog.vue`: `pickerSelectAll`) | Shared multi-select picker action; selects only enabled rows already loaded in the current filtered result. |
| 模型 | Models | `applications/settings.json` (`groups.models`) | Settings group. |
| 服务商和模型 | Providers & models | `applications/settings.json` (`model-connections`) | Model provider registration and connectivity test. |
| 模型用途 | Model usage | `applications/settings.json` (`model-usage`) | Default chat model, embedding model, and vector rebuild. |
| 系统 → 通用 | System → General | `applications/settings.json` (`groups.system-settings`, `general-settings`) | General query parameters (knowledge recall limit, DSL timeout, backend language). |
| 连接 | Connections | `applications/settings.json` (`groups.connections`) | Settings group. |
| 数据适配器 | Data adapters | `applications/settings.json` (`data-adapters`) | Single-source and multi-source datasource setup. |
| 外部 MCP 服务 | External MCP services | `applications/settings.json` (`external-mcp`) | Third-party MCP servers invoked by platform agents. |
| 对外 MCP 服务 | Published MCP services | `applications/settings.json` (`published-mcp`), `platform-core` (`base/en.ts`) | Platform MCP endpoints (`/mcp/analysis-agents`, `/mcp/ops-agent`). |
| 沙箱出网 | Sandbox egress | `applications/settings.json` (`sandbox-egress`), `builtin-panels` (`settings/sandbox-egress/panel.json`) | Domain egress policy and outbound audit records under **System settings → Connections**. |
| 日志与监控 | Logs and monitoring | `applications/settings.json` (`groups.records`) | Settings group. |
| 审计日志 | Audit log | `applications/settings.json` (`audit-log`) | Domain change audit history. |
| 系统监控 | System monitoring | `applications/settings.json` (`system-monitor`) | Running version, build ID, and process/resource view. |
| 域 | Domains | `platform-admin` (`en.ts`: `superAdmin.accountDomains`) | Isolated data and governance space; singular: `domain`. |
| 账号（全局账号） | Accounts / Global accounts | `platform-admin` (`en.ts`: `superAdmin.accountsSection`) | Platform-wide user accounts managed in Super Admin Console. |
| 身份插件 | Identity Plugins | `platform-admin` (`en.ts`: `superAdmin.identityPluginsSection`) | Use lowercase `identity plugin` in running prose. |
| 预览同步 | Preview Sync | `platform-admin` (`en.ts`: `superAdmin.identityPlugins.previewSync`) | Read-only directory sync preview on **Super Admin Console → Identity Plugins**. |
| 立即同步 | Sync Now | `platform-admin` (`en.ts`: `superAdmin.identityPlugins.syncNow`) | Runs directory sync on **Super Admin Console → Identity Plugins**. |
| Turn 取证 | Turn evidence | `workbench-server` (`builtins.ts`) | Evidence inspection view in Quality diagnosis. |
| 发现问题 | Find issues | `workbench-server` (`builtins.ts`) | Quality diagnosis sidebar group: **User feedback** (`用户反馈`), **Test results** (`测试结果`). |
| 查原因 | Find the cause | `workbench-server` (`builtins.ts`) | Quality diagnosis sidebar group: **Turn evidence**, **Operations knowledge**, **Live logs**, **DSL execution**. |
| 回归验证 | Verify fixes | `workbench-server` (`builtins.ts`) | Quality diagnosis sidebar group: **Test cases** (`测试用例`), **Test Execution** (`测试执行`). |
| 实时日志 | Live logs | `workbench-server` (`builtins.ts`) | Service log viewer in Quality diagnosis. |
| DSL 执行 | DSL execution | `workbench-server` (`builtins.ts`) | Direct DSL query diagnostics tool. |
| 运维知识 | Operations knowledge | `workbench-server` (`builtins.ts`) | Diagnostics knowledge entries. |
| 用户反馈 | User feedback | `workbench-server` (`builtins.ts`) | Collected conversation feedback entries. |
| 加入用例 | Add to test cases | `workbench-server` (`services/ops-diagnosis/operation-locales.ts`: `panels.ops.caseSets.actions.addCase`) | Entry on a user feedback record or Turn evidence detail that appends the question to a test case set. |

## 4. Preset and System Agents

| 中文 | English (canonical) | Source | Usage notes |
| --- | --- | --- | --- |
| 智能助手 | Assistant | `workbench-server` (`i18n/locales/en.ts`: `assistant.default.regular.name`, `preset-definitions.ts`) | Default preset agent for everyday data Q&A and page operations (`preset:regular`). |
| 分析助手 | Analyst | `workbench-server` (`i18n/locales/en.ts`: `assistant.default.analysis.name`, `preset-definitions.ts`) | Default preset agent for investigation and reports (`preset:analysis`). |
| 知识治理 | Knowledge governance | `workbench-server` (`i18n/locales/en.ts`: `assistant.default.knowledge-governance.name`) | Default preset agent for knowledge review (`preset:knowledge-governance`). |
| 取数员 | Data retrieval | `conf-defaults/lang/en.json` (`OntologyAgent.retrieval.name`) | Ontology-service retrieval agent invoked via delegation. |

## 5. Core Concepts, Services, and UI Actions

| 中文 | English (canonical) | Source | Usage notes |
| --- | --- | --- | --- |
| 本体 | Ontology | `applications/ontology.json`, `conf-defaults/lang/en.json` | Unified semantic layer of object types, attributes, relations, and capabilities. |
| 数据源 | Data source | `platform-admin` (`shared/en.ts`: `multiSourceSource`) | External database or search engine bound to an ontology. |
| Ontomap | Ontomap | `platform-core` (`ontology-i18n/locales/en.ts`: `nav.ontologyGraph`) | Proper noun; do not translate. |
| 问数 | Data Q&A | Docs convention | Natural-language data questioning in Agent Platform. |
| 绑定 / 预设参数组 | Binding / Preset parameter set | `conf-defaults/lang/en.json` (`PanelForm.bindings`: `Bindings`) | Pre-configured parameter values attached to a `MetricView` (`metric_view_binding`). |
| 入口 | Entry | `workbench-server` (`builtins.ts`: `Application entry`) | Route, menu visibility, and access binding of a panel inside an application. |
| 对象详情 | Object detail | `applications/browser.json` (`browser-object-detail`) | Full-page or drawer view of a single ontology object. |
| 配置呈现 | Configure presentation | `builtin-panels` (`ontology/object-detail/panel.json`, `ontology/data-browser/panel.json`, `ontology/ontology-objects/panel.json`) | Button opening the custom detail panel binding dialog. |
| 可配置对象视图 | Configurable object views | Docs convention | Feature area for binding custom panels to object detail pages. |
| 加入仪表盘 | Add to dashboard | `platform-core` (`base/en.ts`: `addToDashboard`) | Action on a chart or data card in conversation. |
| 创建仪表盘 | Create Dashboard | `platform-core` (`base/en.ts`: `createDashboard`) | Action below an answer to plan a multi-card dashboard. |
| 诊断此 Turn | Diagnose this Turn | `workbench-server` (`i18n/locales/en.ts`: `panels.ops.actions.diagnoseTurn`) | Wrench button on a reply that opens Quality diagnosis with turn context. |
| 吊销全部 API 密钥 | Revoke all API keys | `data-engine-core` (`governance_panel.properties`: `panels.governance.user.operations.revokeApiKey`) | Member detail **More → Revoke all API keys**; revokes every key the member holds in the current domain. |
| API Key（账号菜单） | API keys | `platform-admin` (`shared/en.ts`: `apiKeys.title`) | Account menu at the bottom-left avatar; members create and delete their own keys here. |
| 新建 API Key | New API key | `platform-admin` (`shared/en.ts`: `apiKeys.new`) | Button in the account menu's API keys dialog. |
| 批量生成并导出 API Key | Batch generate & export API keys | `builtin-panels` (`governance/governance-members/panel.json`: `action.batchApiKey`) | Members page batch action for domain administrators. |
| 移出本域 | Remove from domain | `platform-admin` (`en.ts`: `domainAccess.removeMember`) | Revokes domain membership without deleting the global account. |
| 新建域 | Create Domain | `platform-admin` (`en.ts`: `superAdmin.createDomain`) | Button in **Super Admin Console → Domains**. |
| 域管理员账号 / 域管理员密码 | Domain Admin Account / Domain Admin Password | `platform-admin` (`en.ts`: `superAdmin.adminLoginCode`, `adminPassword`) | Form fields in the Create Domain dialog. |
| 修改我的密码 | Change My Password | `platform-admin` (`en.ts`: `superAdmin.changePassword`) | Header menu action for changing the signed-in account's password. |
| 失效（工作流） | Deactivate | `workbench-server` (`i18n/locales/en.ts`: `panels.workflow.operations.deactivate`) | Stops the currently active workflow version. |
| 沙箱试跑 | Sandbox trial | `conf-defaults/lang/en.json` (`Action.sandboxTrial.*`) | Isolated trial run of a write Action before publishing. |
| 派活（委派） | Delegation | Docs convention (`delegationTargets`) | Delegating a scoped subtask from one agent to another (e.g., to Data retrieval). |
| 权限裁决 | Permission enforcement / Authorization decision | Docs convention | Authoritative server-side check performed by `data-engine`. |
| 域配置包 | Domain configuration package | Docs convention (`ontoplato-domain-config`) | Exportable/importable 20-table governance bundle within one instance. |
| 数据适配器插件 | Data adapter plugin | Docs convention (`backend_data/adapters/`) | External Java SPI JAR plugin for non-built-in data sources. |
| 流程执行面（Praxis） | Praxis workflow runtime (`praxis`) | Docs convention | Optional Compose profile executing workflow instances. |
| 统一网关（`gateway`） | Gateway (`gateway`) | `deploy/docker-compose.yml` | Single external HTTP entrypoint (Nginx). |
| 工作台服务（`workbench`） | Workbench (`workbench`) | `deploy/docker-compose.yml` | Unified frontend and Node.js backend service. |
| 本体服务 / 数据引擎（`data-engine`） | Ontology service / Data engine (`data-engine`) | `deploy/docker-compose.yml` | Java service owning semantic models, queries, identity, and permissions. |
| Agent 运行时（`agent-runtime`） | Agent runtime (`agent-runtime`) | `deploy/docker-compose.yml` | Sandboxed agent execution and model gateway container. |

## Knowledge application

| 中文 | English | Source | Meaning |
| --- | --- | --- | --- |
| 本体增强知识库 | Ontology-enhanced knowledge base | `packages/data-engine-core/src/main/resources/applications/episteme.json` | Knowledge application |
| 在线编辑 | Edit online | `apps/workbench/web/src/episteme/EpistemePage.vue` | Opens the configured document editor. |
| 保存为新版本 | Save as new version | `apps/workbench/web/src/episteme/KnowledgeDocumentEditor.vue` | Saves an edited source as a draft for processing and later publication. |
| 知识空间 | Knowledge space | `apps/workbench/web/src/episteme/text.ts` | Document and access management unit. |
| 当前知识空间 | Current knowledge space | `apps/workbench/web/src/episteme/KnowledgeWorkspaceNav.vue` | Selected space. |
| 知识空间权限与范围 | Knowledge space access and scope | `apps/workbench/web/src/episteme/EpistemePage.vue` | Space settings. |
| 删除知识空间 | Delete knowledge space | `apps/workbench/web/src/episteme/EpistemePage.vue` | Deactivate a space. |
| 删除文档 | Delete document | `apps/workbench/web/src/episteme/EpistemePage.vue` | Document deletion preview. |
| 移入回收站 | Move to recycle bin | `apps/workbench/web/src/episteme/EpistemePage.vue` | Recoverable document deletion. |
| 文档回收站 | Document recycle bin | `apps/workbench/web/src/episteme/EpistemePage.vue` | Restore deleted documents. |
| 来源已删除 | Source deleted | `apps/workbench/web/src/episteme/KnowledgeConversation.vue` | Unavailable historical citation. |
| 已归档对话 | Archived conversations | `packages/builtin-panels/workspace/app-builder/panel.json` | App Builder conversation list. |
| 归档对话 | Archive conversation | `packages/builtin-panels/workspace/app-builder/panel.json` | App Builder conversation list. |
| 恢复对话 | Restore conversation | `packages/builtin-panels/workspace/app-builder/panel.json` | App Builder conversation list. |
| 删除对话 | Delete conversation | `packages/builtin-panels/workspace/app-builder/panel.json` | App Builder conversation list. |
| 相关知识 | Related knowledge | `packages/builtin-panels/ontology/object-detail/panel.json` | Object knowledge projection |
| 新建知识空间 | New knowledge space | `apps/workbench/web/src/episteme/KnowledgeWorkspaceNav.vue` | Creates and selects a knowledge space. |
| 个人知识空间 | Personal | `apps/workbench/web/src/episteme/KnowledgeSpaceFields.vue` | Private to the creator unless shared. |
| 部门知识空间 | Department | `apps/workbench/web/src/episteme/KnowledgeSpaceFields.vue` | Uses organization membership for access. |
| 企业共享知识空间 | Company shared | `apps/workbench/web/src/episteme/KnowledgeSpaceFields.vue` | Readable by members of the current domain. |
| 场景知识范围 | Scenario scope | `apps/workbench/web/src/episteme/KnowledgeSpaceFields.vue` | A virtual selection of existing documents. |
| 知识范围 | Knowledge scope | `packages/workbench-server/src/i18n/locales/en.ts` | Limits an Agent's knowledge retrieval. |
| 智能体知识范围 | Agent knowledge scope | `apps/workbench/web/src/episteme/EpistemePage.vue` | Configures scopes for an editable Agent. |
| 可查看 | Reader | `apps/workbench/web/src/episteme/KnowledgeSpaceFields.vue` | Reads a shared knowledge space. |
| 可维护 | Contributor | `apps/workbench/web/src/episteme/KnowledgeSpaceFields.vue` | Reads and maintains a shared knowledge space. |
| 可管理 | Manager | `apps/workbench/web/src/episteme/KnowledgeSpaceFields.vue` | Maintains content and configures sharing. |
| 切片设置 | Chunk settings | `apps/workbench/web/src/episteme/EpistemePage.vue` | Per-upload text chunk length and overlap. |
| 文档间关系 | Document relationships | `apps/workbench/web/src/episteme/DocumentRelations.vue` | Explicit links between documents. |
| 复审与有效期 | Review and validity | `apps/workbench/web/src/episteme/text.ts` | Document date status, independent of extracted content review. |
| 复审日期已到 | Review date reached | `apps/workbench/web/src/episteme/text.ts` | The active document reached its scheduled review date. |
| 有效期已过 | Validity expired | `apps/workbench/web/src/episteme/text.ts` | The active document passed its validity end date. |
| 处理提醒 | Manage reminder | `apps/workbench/web/src/episteme/text.ts` | Opens document metadata to check and update dates. |
| 文档库 | Documents | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 知识检索 | Knowledge search | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 术语表 | Terms | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 对象知识 | Object knowledge | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 上传文档 | Upload documents | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 知识段落 | Passages | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 待审内容 | Pending review | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 版本对比 | Version comparison | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 编辑信息 | Edit details | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 上传新版本 | Upload new version | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 下线文档 | Take offline | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 更多操作 | More actions | `apps/workbench/web/src/episteme/text.ts` | Episteme workspace |
| 文档对象关联率 | Linked document coverage | `apps/workbench/web/src/episteme/text.ts` | Share of active readable documents with confirmed object mentions. |
| 新鲜度 | Freshness | `apps/workbench/web/src/episteme/text.ts` | Share of active readable documents not overdue. |
| 声称采纳率 | Claim adoption | `apps/workbench/web/src/episteme/text.ts` | Share of readable claims carrying applied status. |
| 无答案率 | Unanswered rate | `apps/workbench/web/src/episteme/text.ts` | Share of recorded questions without an answer. |
| 知识体检 | Health checks | `apps/workbench/web/src/episteme/text.ts` | Evidence health findings. |
| 反馈审阅 | Feedback review | `apps/workbench/web/src/episteme/text.ts` | Knowledge feedback review queue. |
| 知识缺口 | Knowledge gaps | `apps/workbench/web/src/episteme/text.ts` | Aggregated recorded unanswered questions. |
| 反向链接 | Backlinks | `apps/workbench/web/src/episteme/ObjectBacklinks.vue` | Object-side source mentions. |
| 已确认提及 | Confirmed mentions | `apps/workbench/web/src/episteme/ObjectBacklinks.vue` | Confirmed source links, not adopted facts. |
| 候选提及 | Candidate mentions | `apps/workbench/web/src/episteme/ObjectBacklinks.vue` | Existing extraction proposals available to reviewers. |
| 核对挂载 | Review link | `apps/workbench/web/src/episteme/ObjectBacklinks.vue` | Review one mention and its object identity. |
| 加入别名 | Add alias | `apps/workbench/web/src/episteme/ObjectBacklinks.vue` | Open a separate term form. |
| 打开原文 | Open source | `apps/workbench/web/src/episteme/KnowledgeEvidence.vue` | Open the cited passage and version. |
| 文档图谱 | Document graph | `apps/workbench/web/src/episteme/text.ts` | Global graph of shared confirmed object mentions. |
| 返回文档图谱 | Back to document graph | `apps/workbench/web/src/episteme/text.ts` | Return from a graph source document. |
| 文档关系 | Document connections | `apps/workbench/web/src/episteme/text.ts` | Local graph through confirmed object mentions. |
| 关系图 | Graph | `apps/workbench/web/src/episteme/DocumentLinks.vue` | Local document connection view. |
| 列表 | List | `apps/workbench/web/src/episteme/DocumentLinks.vue` | Alternative connection view. |
| 展开上下文 | Show context | `apps/workbench/web/src/episteme/KnowledgeEvidence.vue` | Source text and readable neighbors. |
| 折叠分组 | Collapse groups | `apps/workbench/web/src/episteme/ObjectBacklinks.vue` | Collapse source document groups. |
| 展开分组 | Expand groups | `apps/workbench/web/src/episteme/ObjectBacklinks.vue` | Expand source document groups. |
| 市场 | Market | `builtin-panels/workspace/application-gallery/panel.json` | Secondary view in Application gallery combining the merged installable catalog and installed package management. |
| 可安装 / 已安装 | Installable / Installed | `builtin-panels/workspace/application-gallery/panel.json` | Switch inside the Market view between browsing configured source catalogs and managing installed market instances. |
| 我维护的 | Maintained by me | `builtin-panels/workspace/application-gallery/panel.json` | Switch in the Gallery view that replaces the cards with a table of applications the current user has maintenance permission for; each row has export and local-maintenance buttons. |
| 导出 | Export | `builtin-panels/workspace/application-gallery/panel.json` (`market.export`) | Row button in the Maintained by me table that opens the export form. |
| 导出安装包 | Export package | `builtin-panels/workspace/application-gallery/panel.json` | Export a maintainable application as a market package ZIP archive. |
| 市场包 | Market package | `builtin-panels/workspace/application-gallery/panel.json` | Portable ZIP archive distributed for market installation and upgrade. |
| 统一清单 | Unified manifest | Docs convention (`ontoplato-market.json`) | Market manifest every market package carries next to its original format. |
| 包标识 | Package ID | `workbench-server` (`en.ts`: `panels.market.packageId`) | Market identifier in `publisher:kind:name` form, without source level. |
| 公开来源 / 私有来源 | Public source / Private source | `builtin-panels/workspace/application-gallery/panel.json` | Market sources a deployment reads its catalog from. |
| 来源仓 | Source repository | Docs convention | Reviewed repository whose pipeline runs `market-cli stage` and publishes a market source. |
| 从文件安装 | Install from file | `builtin-panels/workspace/application-gallery/panel.json` | Upload market package ZIP archive(s), review preflight, map inputs, and publish directly. |
| 转为本地维护 | Transfer to local maintenance | `builtin-panels/workspace/application-gallery/panel.json` | Irreversibly detach a market-managed application so the current domain maintains it locally. |
| 市场托管（受管） | Managed by market | `builtin-panels/workspace/application-gallery/panel.json` | Managed state of an application installed from the market; prevents direct local edits until transferred to local maintenance. |
| 执行引擎 | Execution engine | `workbench-server` (`en.ts`: `panels.agentForm.engine`) | Agent field selecting the engine that runs the model-and-tool loop for new sessions. |
| 执行引擎适配器 | Execution engine adapter | `platform-admin` (`en.ts`: `kindExecutionEngineAdapter`) | Market kind `execution-engine-adapter`; deployment-level plugin loaded by `agent-runtime`. Lowercase in running prose. |
| 本次启动运行态 / 磁盘待生效变更 | Runtime this startup / Pending disk changes | `platform-admin` (`en.ts`: `runtimeLoadedColumn`, `pendingChangesColumn`) | Installed deployment plugin columns in Super Admin Console → Market. |
| 已加载 / 失败 | Loaded / Failed | `platform-admin` (`en.ts`: `runtimeStatusLoaded`, `runtimeStatusFailed`) | Runtime state of an installed deployment plugin at this startup. |
| 待启用 / 待替换 / 待移除 | Pending enable / Pending replacement / Pending removal | `platform-admin` (`en.ts`: `pendingEnable`, `pendingReplace`, `pendingRemove`) | Disk changes that take effect after the owning service restarts. |
| 任一等价来源即可 | Accept any equivalent source | `apps/workbench/web/src/episteme/KnowledgeRecordsPanel.vue` | Curator-confirmed alternative evidence. |
| 失败环节 | Failure stage | `apps/workbench/web/src/episteme/KnowledgeRecordsPanel.vue` | Retrieval, citation, or answer-status failure. |
| 受策略限制的片段 | Policy-restricted chunks | `apps/workbench/web/src/episteme/EpistemePage.vue` | Chunks blocked from embedding by label policy. |
