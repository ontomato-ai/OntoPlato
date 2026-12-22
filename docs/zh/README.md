# OntoPlato 文档

本目录面向使用 OntoPlato 的 Agent 与实施工程师。不知道从哪读起时，直接按手里要做的事在下表找对应页面。

## 按任务找文档

| 你要做什么 | 先看这里 |
| --- | --- |
| 从业务问题体验本体、证据追溯、能力复用与权限治理 | [入门体验](manufacturing-demo.md) |
| 在已有实例上跑通第一次只读查询，确认 Agent 能连上平台 | [快速入门](quickstart.md) |
| 搞清楚平台整体分层、各服务职责、数据流、部署形态与扩展点 | [架构](architecture.md) |
| 建业务模型、接数据源、调整映射或导入本体 | [模型与数据](capabilities/model-and-data.md) |
| 为多个对象类型定义统一契约、实现映射、Interface 查询或动作分派 | [建模 Interface](capabilities/model-and-data.md#model-interfaces) |
| 为额外数据源安装或开发外部数据适配器插件 | [数据适配器插件](capabilities/data-adapter-plugins.md) |
| 为外部账密认证、单点跳转登录或目录同步安装、开发身份插件 | [身份插件开发与安装](identity-plugins/development-and-install.md) |
| 把一种新的编码 Agent 引擎接入平台：开发、安装执行引擎适配器并在智能体里选用 | [执行引擎适配器开发与安装](capabilities/execution-engine-adapters.md) |
| 把做好的应用、组件包、技能、身份插件、数据适配器或执行引擎适配器打成市场包并提交到公开或私有来源 | [制作与提交市场包](capabilities/market-packages.md) |
| 查本体结构、自然语言问数、调用已发布指标或交付数据集 | [查询与指标](capabilities/query-and-metrics.md) |
| 执行业务动作、编排工作流，或按计划自动触发任务 | [动作与工作流](capabilities/actions-and-workflows.md) |
| 查成员、角色、权限策略和数据权限，或用 Agent 配权限 | [身份与访问](capabilities/identity-and-access.md) |
| 打开现有应用和个人看板，或找应用搭建与 SDK 参考 | [应用与工作台](capabilities/apps-and-workbench.md) |
| 配置智能体、技能和 MCP，或排查某次运行的日志与产物 | [智能体与技能](capabilities/agents-and-skills.md) |
| 给平台内或外部 Agent 选接入方式，定位接口契约 | [接入接口](reference/interfaces.md) |
| 使用 Docker Compose 与 GHCR 镜像部署全新实例、首次登录并创建业务域 | [安装 OntoPlato](deployment/install.md) |
| 配置访问地址、初始超管、认证密钥、模型、数据源或可选扩展 | [配置 OntoPlato](deployment/configuration.md) |
| 了解 DataGov 治理应用、部署步骤与验证方式 | [DataGov 融合](fusion/README.md) |
| 查当前版本、看服务日志、备份数据并定位故障 | [运维](deployment/operations.md) |
| 在同实例不同域之间发布配置包，或从备份恢复 | [域配置](deployment/operations.md#发布备份与恢复域配置) |
| 拉取新镜像更新现有部署，或配置可选自动更新 | [更新部署](deployment/operations.md#更新部署) |
| 了解单仓源码结构、本地构建或查找公开镜像 | [构建与发布](deployment/build-and-release.md) |
| 启动本地开发栈（Node、Vite、Java 数据引擎与一键全栈开发） | [本地开发与构建](deployment/development.md) |
| 查看单个本体对象详情，或为其配置自定义详情面板与对象视图 | [可配置对象视图](capabilities/object-views.md) |
| 了解本体增强知识库（Episteme）的文档入库、本体关联、三路检索、MCP 与治理接口 | [本体增强知识库接口](reference/episteme-kernel.md) |
| 按端到端步骤演示并验收本体增强知识库的核心能力 | [本体增强知识库 P0 演示与验收](capabilities/episteme-p0-demo.md) |
| 按产品界面设计规范、页面架构与智能体交互约定设计或实现页面 | 仓内 `docs/design/DESIGN.md` / `docs/design/AGENT-INTERACTIONS.md` |
| 将存量定时任务升级为统一任务触发 | [将存量定时任务升级为统一任务触发](deployment/platform-schedules-upgrade.md) |
| 查看 5.0 系列版本变化、升级要求与不兼容改动 | [OntoPlato 5.0 版本说明](release-notes/5.0.md) |

## 常用产品术语

页面导航、技能文档和接口说明均使用下表中的统一叫法，跨中英文查对照时直接翻这里。

| 中文 | English | 对应页面 |
| --- | --- | --- |
| 个人工作台 | Personal workspace | [应用与工作台](capabilities/apps-and-workbench.md#使用已有应用与个人看板) |
| 应用广场 | Application gallery | [应用与工作台](capabilities/apps-and-workbench.md#使用已有应用与个人看板) |
| 智能体平台 | Agent platform | [智能体与技能](capabilities/agents-and-skills.md) |
| 个人看板 | Personal boards | [应用与工作台](capabilities/apps-and-workbench.md#使用已有应用与个人看板) |
| 任务触发 | Task triggers | [动作与工作流](capabilities/actions-and-workflows.md#安排任务触发) |
| 对象浏览器 | Object browser | [模型与数据](capabilities/model-and-data.md#连接数据源导入与验证) |
| 本体增强知识库 | Ontology-enhanced knowledge base | [本体增强知识库接口](reference/episteme-kernel.md) |
| 智能体构建 | Agent Builder | [智能体与技能](capabilities/agents-and-skills.md#配置智能体技能与-mcp) |
| 应用构建 | App builder | [应用与工作台](capabilities/apps-and-workbench.md#查找应用搭建与-sdk-参考) |
| 本体管理器 | Ontology manager | [模型与数据](capabilities/model-and-data.md) |
| 质量诊断 | Quality diagnosis | [智能体与技能](capabilities/agents-and-skills.md#定位一次运行的问题) |
| 权限管理 | Permissions | [身份与访问](capabilities/identity-and-access.md) |
| 系统设置 | System settings | [配置 OntoPlato](deployment/configuration.md) |
| 本体、对象类型、属性、关系类型 | Ontology, object type, attribute, relation type | [模型与数据](capabilities/model-and-data.md) |
| 数据源 | Data source | [模型与数据](capabilities/model-and-data.md) |
| 问数、业务知识 | Data Q&A, business knowledge | [查询与指标](capabilities/query-and-metrics.md) |
| 函数、指标视图（指标） | Function, MetricView | [查询与指标](capabilities/query-and-metrics.md) |
| 动作、工作流 | Action, workflow | [动作与工作流](capabilities/actions-and-workflows.md) |
| 域、角色、数据权限 | Domain, role, data permissions | [身份与访问](capabilities/identity-and-access.md) |
| 策略（权限策略） | Permission policy | [身份与访问](capabilities/identity-and-access.md#定位需要哪类授权) |
| 应用、入口、面板 | Application, entry, panel | [应用与工作台](capabilities/apps-and-workbench.md) |
| 投影、组件 | Projection, component | [应用与工作台](capabilities/apps-and-workbench.md#查找应用搭建与-sdk-参考) |
| 智能体、技能、会话 | Agent, skill, session | [智能体与技能](capabilities/agents-and-skills.md) |
