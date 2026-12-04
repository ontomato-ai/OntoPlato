<p align="center">
  <img src="apps/workbench/web/public/ontoplato-mark.svg" alt="OntoPlato" width="96">
</p>

<h1 align="center">OntoPlato</h1>

<p align="center">
  <b>一套企业本体，让智能体可问数、可办事、守权限。</b>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Modified%20Apache%202.0-0aaeb2" alt="License: Modified Apache 2.0"></a>
  <a href="https://github.com/ontomato-ai/OntoPlato/tags"><img src="https://img.shields.io/github/v/tag/ontomato-ai/OntoPlato?include_prereleases&label=version&color=0869ed" alt="Version"></a>
  <a href="docs/zh/deployment/install.md"><img src="https://img.shields.io/badge/docker-amd64%20%7C%20arm64-28bd70" alt="Docker: amd64 | arm64"></a>
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="#快速上手">快速上手</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="#主要能力">主要能力</a> ·
  <a href="docs/zh/README.md">中文文档</a> ·
  <a href="https://github.com/ontomato-ai/OntoPlato/discussions">讨论区</a>
</p>

**OntoPlato** 是开源的企业级本体（语义层）与智能体平台，面向需要将业务数据、指标口径、业务动作、工作流与访问策略统一治理的企业团队、交付工程师和 AI Agent。你把对象类型、属性、关系类型、指标视图、动作与权限策略在本体里沉淀一次并映射到现有数据源上；人、平台内智能体、外部编码 Agent 与面板应用全部基于同一套模型协作，由平台统一做权限裁决与正式重跑取数，解决多入口口径不一、权限难兜底与业务应用反复重造的问题。

## 为什么选择 OntoPlato

如果每个智能体和应用都直接查底层表，每个入口都要重新猜测业务含义并重复实现权限控制。OntoPlato 把本体、沙箱化智能体与服务端统一权限裁决收拢在同一平台中：

- **一套本体沉淀业务语义，不再每次靠猜。** 对象类型、属性、关系类型、业务知识、指标视图与动作在现有数据源上统一建模一次，不改动底层物理表结构，Web 界面、智能体与外部调用方共用同一套定义。
- **全链路统一权限裁决，权限由服务端兜底。** 本体服务（`data-engine`）是管理操作、入口与对象访问以及行列数据权限的唯一裁决权威——行条件在查询前过滤，未授权列在输出边界遮罩，无论调用来自人、智能体、面板、API 还是 MCP 客户端。
- **受权探索加正式重跑，结果可核对。** 智能体脚本与代码在隔离沙箱（`nsjail` + `seccomp`）内执行；自然语言问数优先复用已发布指标视图，或按需委派给**取数员**在权限范围内探索，最终由本体服务以调用方真实权限正式重跑 DSL 或 Python 配方并交付可核对数据集与执行回执（被采纳的结果还会触发异步程序质检）。
- **底座与应用分层，不改源码即可持续扩展。** 平台内核与上层业务资产分层，通过 Java SPI 数据适配器插件与身份插件、20 个中英双语 Agent 技能、SDK 面板与组件包以及双向 MCP，团队无需修改产品源码即可对接企业系统并持续搭建专属应用。

## 系统架构

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
    <img src="docs/assets/architecture-light.svg" alt="OntoPlato 运行时服务与调用架构" width="960">
  </picture>
</p>

- **服务职责清晰分离。** `gateway`（Nginx）是面向网络的唯一 HTTP 入口；`workbench`（Node.js + Vue 3）承载统一浏览器前端、面板、仪表盘、技能目录与对外 MCP；`data-engine`（Java）拥有语义模型、多源查询编译、正式重跑、任务触发、插件加载与唯一权限裁决；`agent-runtime`（Node.js + Python）在 `nsjail`/`seccomp` 沙箱与独立 LiteLLM 模型网关中运行智能体；可选 `praxis` 服务通过按域只追加事件账本推进工作流实例。
- **按域组织四层业务本体。** 在平台内核（全局账号、会话、凭据、模型库、技能目录）之外，每个相互隔离的业务域将资产划分为**事实层**（对象类型、属性、关系、组织）、**能力层**（指标视图、函数、动作、工作流、任务触发、技能、业务知识）、**治理层**（角色、管理操作/入口与对象/数据权限策略）和**产品层**（基础组件、投影、面板、应用、智能体、仪表盘）。
- **服务间不跨表直读，存储归属明确。** 各服务在私有容器网络中全部经接口协作，默认共用一套 `PostgreSQL 18`（含 `pgvector`）实例并按独立库或 Schema 分存：完整会话记录与文件产物归 `agent-runtime`，业务索引与界面资产归 `workbench`，语义模型、权限与取数回执归 `data-engine`。
- **按需启用扩展，部署边界透明。** 4 个核心应用镜像加 1 套 PostgreSQL 18 即可先启动、登录并建域；外部对话与向量模型、业务数据源、插件、`praxis` 与外部 MCP 按需启用。公开交付以单机 Docker Compose（`amd64` / `arm64`）为主，`agent-runtime` 当前为单实例架构。

完整数据流、安全边界与技术栈详见[系统架构](docs/zh/architecture.md)。

## 一个例子：从本体定义到受权取数

在 OntoPlato 中，业务域的模型结构与物理映射用一份 **ontomap** JSON 描述——每个对象类型映射到真实表或集合，每条关系用有向谓词表达业务关联。精简示例如下：

```json
{
  "datasetDesc": "员工与部门",
  "classList": ["dept", "emp"],
  "classDefs": [
    {
      "name": "dept",
      "showName": "部门",
      "desc": "组织内的业务部门",
      "attrs": [
        { "name": "id", "showName": "编号", "desc": "部门主键", "type": "varchar", "bizzKey": true, "enable": true, "primaryKey": true },
        { "name": "name", "showName": "名称", "desc": "部门名称", "type": "varchar", "bizzKey": true, "enable": true, "primaryKey": false }
      ]
    },
    {
      "name": "emp",
      "showName": "员工",
      "desc": "在职员工",
      "attrs": [
        { "name": "id", "showName": "编号", "desc": "员工主键", "type": "varchar", "bizzKey": true, "enable": true, "primaryKey": true },
        { "name": "dept_id", "showName": "所属部门", "desc": "部门主键", "type": "varchar", "bizzKey": false, "enable": true, "primaryKey": false },
        { "name": "age", "showName": "年龄", "desc": "周岁年龄", "type": "int", "bizzKey": false, "enable": true, "primaryKey": false }
      ]
    }
  ],
  "relationshipDefs": {
    "emp_belongs_to_dept": {
      "fromClass": "emp",
      "toClass": "dept",
      "type": "fk",
      "desc": "属于",
      "fromField": "dept_id",
      "toField": "id"
    }
  }
}
```

你很少需要手写这份文件——可以直接在**本体管理器**里可视化建模，或让 Agent 通过 `ontoplato-model-builder` 技能读取现有库结构生成并同步 ontomap，全程不改动底层源表。建模完成后，一次业务提问（例如“按部门统计在职员工人数”）在所有入口都会经过同一条治理闭环：

1. **权限收窄与裁决。** `data-engine` 核验调用方所在域的角色，与智能体限定范围取交集，在查库前拼入行过滤条件，并在返回边界按列权限遮罩未授权字段。
2. **指标复用或正式重跑。** 在**智能体平台**（或经 `ontoplato-analyst` / `/mcp/analysis-agents`）提问时，智能体先召回已发布**指标视图**与已审核**业务知识**；需要临时分析时委派给**取数员**探索并提交 DSL 或 Python 配方，再由 `data-engine` 按调用方真实权限正式重跑，签发可核对数据集与执行回执。
3. **跨入口统一复用。** 同一套本体定义与已发布指标视图直接驱动**仪表盘**、**对象浏览器**、**可配置对象视图**、**动作**以及外部 API/MCP 调用，口径与权限完全一致。

## 主要能力

- **[模型与数据](docs/zh/capabilities/model-and-data.md)** — 将对象类型、属性、关系与向量附件映射到 12 种内置数据适配器（PostgreSQL、MySQL、SQL Server、GaussDB、ClickHouse、DuckDB、MongoDB、ArangoDB、Neo4j、Elasticsearch、OpenSearch、M3），支持单源与多源路由（M3 不可加入多源；GaussDB 当前仅支持查询），且不改动底层物理表。
- **[数据适配器插件](docs/zh/capabilities/data-adapter-plugins.md)** — 通过独立 Java SPI JAR 目录加载外部数据适配器（官方达梦、IBM DB2、Oracle 适配器托管在 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)，并支持自研），无需修改产品镜像。
- **[查询与指标](docs/zh/capabilities/query-and-metrics.md)** — 查询本体结构与执行 DSL，支持带服务端正式重跑与异步质检的自然语言问数，沉淀可复用的指标视图与函数，并审核治理业务知识。
- **[动作与工作流](docs/zh/capabilities/actions-and-workflows.md)** — 执行受权限校验的业务写入动作，结合可选流程执行面 `praxis` 编排多步工作流（当前支持经执行面接口推进的 `fixed` 与 `human` 步骤，暂不支持模型决策步与内置审批页），并通过统一任务触发按计划自动运行。
- **[身份与访问](docs/zh/capabilities/identity-and-access.md)** — 按业务域隔离资产，由本体服务对每次用户、智能体与接口调用统一裁决管理操作、入口与对象策略、组织共享及行列数据权限。
- **[身份插件](docs/zh/identity-plugins/development-and-install.md)** — 在本地登录之外通过 Java SPI 插件扩展外部账密认证、单点跳转登录（CAS、OIDC、OAuth2、企业微信）与目录同步（官方标准 LDAP 与企业微信插件托管在 [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)）。
- **[应用与工作台](docs/zh/capabilities/apps-and-workbench.md)** — 在单一浏览器界面内整合个人工作台、应用广场、基于指标视图的仪表盘，以及通过 SDK 装配的产品层面板与应用。
- **[可配置对象视图](docs/zh/capabilities/object-views.md)** — 为单个对象类型绑定自定义产品层详情面板，组合展示属性、关联对象、已发布指标视图与业务动作，并保持严格的服务端权限校验。
- **[智能体与技能](docs/zh/capabilities/agents-and-skills.md)** — 配置预置与自定义智能体及可派活名单，管理 20 个官方双语技能与域自定义技能、双向 MCP 服务以及内置运维诊断（`/ops`）。
- **[接入接口](docs/zh/reference/interfaces.md)** — 通过技能 CLI、本体 HTTP 接口与无状态 Streamable HTTP 对外 MCP 端点（`/mcp/analysis-agents`、`/mcp/ops-agent`）接入外部 Agent 与第三方系统，凭域 API Key 或登录令牌鉴权。

## 快速上手

OntoPlato 发布多架构（`amd64` / `arm64`）容器镜像（`ghcr.io/ontomato-ai/ontoplato-{workbench,data-engine,agent-runtime,gateway,praxis}`）与单机 Docker Compose 编排，对外仅暴露 `gateway` 端口（默认 `3000`）。常规部署请按所检出的版本标签固定具体镜像版本（如 `5.0.0`）；滚动镜像通道为 `latest`（仅 `main` 正式版）、`rc`（`release/*` 发布候选）与 `dev`（`develop` 日常开发）。

- **[安装 OntoPlato](docs/zh/deployment/install.md)** — 使用 Docker Compose 部署全新实例、以 `superAdmin` 首次登录并创建第一个业务域。
- **[配置 OntoPlato](docs/zh/deployment/configuration.md)** — 配置访问地址、认证密钥、模型服务商、数据源以及可选的 `praxis` 与外部插件。
- **[快速入门](docs/zh/quickstart.md)** — 将 `ontoplato-query` 接到已配置好的业务域，跑通第一次只读本体查询验证。
- **[OntoPlato 5.0 版本说明](docs/zh/release-notes/5.0.md)** 与 **[运维](docs/zh/deployment/operations.md)** — 核对 5.0.0 升级要求（4.1.x 存量部署须走离线跨代迁移流程）、备份策略与日常更新。

## Agent 技能

OntoPlato 将全部 **20 个官方 `ontoplato-*` 技能**统一维护在 [`skills/`](skills/README.md)（`skills/zh/` 与 `skills/en/` 中英同源），平台内智能体与外部编码 Agent 共用完全同一份文件（外部执行技能脚本需要 **Node.js 24+**）。推荐直接从运行实例的 **本体管理器 → 能力层 → 技能** 导出与当前版本配对的完整技能 ZIP（如 `ontoplato-report` 的离线 PPT 渲染依赖会自动打包在内），也可按 [`skills/README.md`](skills/README.md) 的说明通过 `skills` CLI 安装并查看完整技能清单。

## 文档索引

面向运维人员、开发者与 AI Agent 的完整中英文文档维护在 [`docs/`](docs/README.md)：

- **文档导航**：[简体中文文档](docs/zh/README.md) · [English Documentation](docs/en/README.md) · [语言入口](docs/README.md)
- **部署与运维**：[安装 OntoPlato](docs/zh/deployment/install.md) · [配置 OntoPlato](docs/zh/deployment/configuration.md) · [运维](docs/zh/deployment/operations.md) · [OntoPlato 5.0 版本说明](docs/zh/release-notes/5.0.md)
- **架构与参考**：[系统架构](docs/zh/architecture.md) · [快速入门](docs/zh/quickstart.md) · [接入接口](docs/zh/reference/interfaces.md) · [官方插件仓](https://github.com/ontomato-ai/ontoplato-plugins)
- **开发与构建**：[本地开发与构建](docs/zh/deployment/development.md) · [构建与发布](docs/zh/deployment/build-and-release.md)

## 参与贡献

- **问答与想法**：[GitHub Discussions](https://github.com/ontomato-ai/OntoPlato/discussions)
- **缺陷反馈与功能建议**：[GitHub Issues](https://github.com/ontomato-ai/OntoPlato/issues)
- **贡献流程、测试规范与贡献者条款**：[`CONTRIBUTING.md`](CONTRIBUTING.md)
- **本地开发与容器镜像构建**：[本地开发与构建](docs/zh/deployment/development.md) · [构建与发布](docs/zh/deployment/build-and-release.md)

## 安全

请勿在公开的 Issue、讨论区或 Pull Request 中报告安全漏洞。请按 [`SECURITY.md`](SECURITY.md) 的说明，通过本仓库的 **Security → Report a vulnerability** 页面私下提交。

## 开源协议

本仓库全部内容统一采用附带附加条款的修改版 Apache License 2.0 许可协议，完整条款见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)。早期 Ontomato 核心此前在 [`ontomato-ai/Ontomato`](https://github.com/ontomato-ai/Ontomato) 仓库按 Apache License 2.0 开发和发布，在那里发布过的版本仍按该协议提供。
