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
  <a href="#分支与版本">分支与版本</a> ·
  <a href="#快速上手">快速上手</a> ·
  <a href="#主要能力">主要能力</a> ·
  <a href="#系统架构">系统架构</a> ·
  <a href="docs/zh/README.md">中文文档</a>
</p>

**OntoPlato** 是开源的企业级本体（语义层）与智能体平台。它将现有数据源中的业务对象、指标口径、业务动作和访问策略组织为统一模型，让人、智能体与应用在同一套业务语义和权限下协作。

适合希望将 AI 接入企业数据与业务操作的研发团队、实施团队和业务应用构建者。平台提供从理解数据、核对答案到受控执行和应用交付的共同基础。

## 为什么选择 OntoPlato

- **统一业务语义**：在已有数据源之上定义对象、关系和业务知识，复用指标与动作，减少不同入口各自解释数据、重复实现口径的问题。
- **答案有据可查**：复用已发布指标，或由取数员提交 DSL / Python 配方，经过正式重跑后交付数据集和执行回执，便于核对来源、范围和计算逻辑。
- **权限由服务端执行**：按业务域组织资产，统一裁决管理操作、入口与对象访问、行列数据权限。智能体和外部接口同样受约束。
- **业务能力可持续复用**：将本体与计算逻辑用于对话、对象详情、仪表盘和应用，通过技能、SDK、插件和 MCP 扩展。

## 分支与版本

| 你的目标 | 对应分支 | 从哪里开始 |
| --- | --- | --- |
| 部署稳定版本 | [`main`](https://github.com/ontomato-ai/OntoPlato/tree/main) 是正式发布分支，在正式版本发布时更新。 | 从 [Releases](https://github.com/ontomato-ai/OntoPlato/releases) 选择 `v5.0.x` 这类正式版本，使用对应的固定版本镜像。 |
| 试用 OntoPlato 5.0 或跟进 5.0 修复 | [`release/5.0`](https://github.com/ontomato-ai/OntoPlato/tree/release/5.0) 用于验证和修复 5.0 候选版本，以及维护 5.0 补丁。 | 试用时从 [Tags](https://github.com/ontomato-ai/OntoPlato/tags) 选择已发布的 `v5.0.x-rc.N` 标签，使用同版本镜像。 |
| 跟进日常开发或参与贡献 | [`develop`](https://github.com/ontomato-ai/OntoPlato/tree/develop) 是日常开发分支。 | 从 `develop` 创建工作分支，并向 `develop` 提交 PR。参见[贡献指南](CONTRIBUTING.md)。 |

如果目标版本尚未正式发布，可选一个 RC 在测试环境试用。需要复现安装时，请使用同一固定版本的部署文件和镜像。`latest`、`rc`、`dev` 为滚动镜像标签，会随各自通道的新构建更新。参见[构建与发布](docs/zh/deployment/build-and-release.md)。

## 快速上手

**首次使用建议按“部署实例 → 准备业务域 → 体验完整业务问题”的顺序进行。** 已有可用实例和示例域时，可直接进入第 3 步。

| 步骤 | 入口 | 完成后你将获得 |
| --- | --- | --- |
| 1. 启动平台 | [安装 OntoPlato](docs/zh/deployment/install.md) | 部署 Docker Compose 服务，完成首次登录并创建独立业务域 |
| 2. 准备数据与模型 | [配置 OntoPlato](docs/zh/deployment/configuration.md) | 为业务域配置模型和数据源；初次体验也可按下一步教程安装虚构示例数据 |
| 3. 体验核心设计 | [平台入门体验](docs/zh/manufacturing-demo.md) | 围绕一个业务问题，理解本体、证据追溯、能力复用与权限治理，并保存可再次使用的业务入口 |

入门教程提供可复现的制造经营示例及管理员准备步骤，不要求你先接入真实业务数据。示例数据全部虚构；模型服务需要自行配置，模型调用可能产生费用。

如果你的目标不同，可直接选择对应路径：

- **已有业务域，验证外部 Agent 接入**：按[连接与首次查询](docs/zh/quickstart.md)使用 `ontoplato-query` 验证结构和只读查询。
- **准备参与源码开发**：按[本地开发与构建](docs/zh/deployment/development.md)启动开发环境，并阅读[贡献指南](CONTRIBUTING.md)。
- **维护或升级现有部署**：阅读[运维](docs/zh/deployment/operations.md)和[版本说明](docs/zh/release-notes/5.0.md)。

## 主要能力

| 能力 | 用途 | 文档 |
| --- | --- | --- |
| 本体与数据接入 | 定义对象、属性、关系与业务知识，映射现有数据源 | [模型与数据](docs/zh/capabilities/model-and-data.md) |
| 问数与指标 | 自然语言查询、正式数据集、指标复用与候选审核 | [查询与指标](docs/zh/capabilities/query-and-metrics.md) |
| 动作与流程 | 受控业务写入、工作流与定时任务 | [动作与工作流](docs/zh/capabilities/actions-and-workflows.md) |
| 权限治理 | 域隔离、角色、入口授权与行列数据权限 | [身份与访问](docs/zh/capabilities/identity-and-access.md) |
| 应用与工作台 | 个人工作台、仪表盘、面板和业务应用 | [应用与工作台](docs/zh/capabilities/apps-and-workbench.md) |
| 对象详情 | 围绕单个业务对象组合属性、关联、指标与动作 | [可配置对象视图](docs/zh/capabilities/object-views.md) |
| 智能体与技能 | 配置智能体、委派范围、领域技能与 MCP 工具 | [智能体与技能](docs/zh/capabilities/agents-and-skills.md) |

<a id="工作原理"></a>
<a id="一个例子从本体定义到受权取数"></a>

## 系统架构

每个业务域以事实、能力、治理和产品四层组织资产：事实描述对象与关系，能力定义计算与操作，治理约束访问，产品提供人和智能体使用这些能力的入口。下图展示对应的运行时服务分工。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.svg">
    <img src="docs/assets/architecture-light.svg" alt="OntoPlato 运行时服务与调用架构" width="960">
  </picture>
</p>

| 服务 | 职责 |
| --- | --- |
| `gateway` | 统一网络入口与请求路由 |
| `workbench` | 浏览器工作台、会话入口、面板、应用与交互资产 |
| `data-engine` | 本体、数据访问、权限裁决、正式重跑与任务触发 |
| `agent-runtime` | 智能体运行、隔离沙箱、模型调用、会话与文件产物 |
| `praxis`（可选） | 工作流实例推进与执行事件记录 |

数据查询由本体服务统一执行权限裁决：智能体可复用已发布指标，或提交最终配方进行正式重跑，交付数据集与执行回执。业务写入按目标、权限、执行条件及相应确认流程处理。执行回执用于核对取数过程，异步质检评估配方与问题的匹配情况；模型撰写的业务结论仍需核读。

标准部署为单机 Docker Compose，支持 `amd64` 与 `arm64`，使用 PostgreSQL 18 与 `pgvector`。四个核心应用服务及数据库可先启动，模型、业务数据源和扩展按需配置。`agent-runtime` 当前采用单实例架构；工作流执行需启用可选的 Praxis，现有流程能力与限制见对应指南。

生产或稳定测试部署请使用与源码标签配对的固定镜像版本。`latest`、`rc`、`dev` 为滚动通道，分别对应正式发布、发布候选与日常开发。服务通信、数据归属及本体分层详见[系统架构](docs/zh/architecture.md)，部署要求详见[安装指南](docs/zh/deployment/install.md)。

<a id="agent-技能"></a>

## 扩展与集成

- **Agent Skills**：平台内智能体与外部 Agent 复用同一套双语技能。优先从运行实例导出版本匹配的完整技能包；目录与安装说明见[技能目录](skills/README.md)。
- **API 与 MCP**：让外部智能体和系统在域身份与权限约束下调用平台能力，见[接入接口](docs/zh/reference/interfaces.md)。
- **数据适配器**：内置关系型、文档、搜索和图数据库适配器，也可通过 Java SPI 扩展。各适配器的查询、写回和多源能力存在差异，见[数据适配器插件](docs/zh/capabilities/data-adapter-plugins.md)。
- **身份集成**：通过身份插件对接外部账密认证、单点登录与目录同步，见[身份插件指南](docs/zh/identity-plugins/development-and-install.md)。官方扩展维护在[插件仓库](https://github.com/ontomato-ai/ontoplato-plugins)。

## 文档索引

[中文文档](docs/zh/README.md)与[English documentation](docs/en/README.md)提供按任务组织的操作指南与接口参考。

| 目标 | 入口 |
| --- | --- |
| 理解产品并完成首次体验 | [平台入门体验](docs/zh/manufacturing-demo.md) |
| 理解架构与设计边界 | [系统架构](docs/zh/architecture.md) |
| 部署、配置与日常维护 | [安装](docs/zh/deployment/install.md) · [配置](docs/zh/deployment/configuration.md) · [运维](docs/zh/deployment/operations.md) |
| 开发、构建与发布 | [本地开发](docs/zh/deployment/development.md) · [构建与发布](docs/zh/deployment/build-and-release.md) |

## 参与贡献

- [获取帮助](SUPPORT.md#简体中文) · [报告问题或提出建议](https://github.com/ontomato-ai/OntoPlato/issues/new/choose) · [社区行为准则](CODE_OF_CONDUCT.md#简体中文)
- **贡献流程、测试规范与贡献者条款**：[`CONTRIBUTING.md`](CONTRIBUTING.md)
- **本地开发与容器镜像构建**：[本地开发与构建](docs/zh/deployment/development.md) · [构建与发布](docs/zh/deployment/build-and-release.md)

## 安全

请勿在公开的 Issue、讨论区或 Pull Request 中报告安全漏洞。请按 [`SECURITY.md`](SECURITY.md) 的说明，通过本仓库的 **Security → Report a vulnerability** 页面私下提交。

## 开源协议

本仓库全部内容统一采用附带附加条款的修改版 Apache License 2.0 许可协议，完整条款见 [`LICENSE`](LICENSE) 与 [`NOTICE`](NOTICE)。早期 Ontomato 核心此前在 [`ontomato-ai/Ontomato`](https://github.com/ontomato-ai/Ontomato) 仓库按 Apache License 2.0 开发和发布，在那里发布过的版本仍按该协议提供。
