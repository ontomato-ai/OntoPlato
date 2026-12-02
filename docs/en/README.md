# OntoPlato documentation

This directory is for Agents and implementation engineers using OntoPlato. If you are not sure where to start, find the page for the task at hand in the table below.

## Find documentation by task

| What you want to do | Start here |
| --- | --- |
| Run a first read-only query on an existing instance and confirm an Agent can connect to the platform | [Quickstart](quickstart.md) |
| Find out which repository or service owns a capability, interface, or error | [Architecture](architecture.md) |
| Create a business model, connect a data source, adjust mappings, or import an ontology | [Model and data](capabilities/model-and-data.md) |
| Install or build external data adapter plugins for additional data sources | [Data adapter plugins](capabilities/data-adapter-plugins.md) |
| Install or develop identity plugins for external password auth, redirect SSO, or directory sync | [Identity plugin development and installation](identity-plugins/development-and-install.md) |
| Inspect ontology structure, ask data questions in natural language, call a published metric, or deliver a dataset | [Query and metrics](capabilities/query-and-metrics.md) |
| Run a business action, orchestrate a workflow, or schedule automatic task runs | [Actions and workflows](capabilities/actions-and-workflows.md) |
| Look up members, roles, permission policies, and data permissions, or configure permissions with an Agent | [Identity and access](capabilities/identity-and-access.md) |
| Open an existing application or dashboard, or find app-building and SDK references | [Apps and workbench](capabilities/apps-and-workbench.md) |
| Configure agents, skills, and MCP, or investigate the logs and artifacts of a run | [Agents and skills](capabilities/agents-and-skills.md) |
| Choose how to connect an in-platform or external Agent, and locate interface contracts | [Interfaces](reference/interfaces.md) |
| Deploy a new instance with Docker Compose and GHCR images, sign in for the first time, and create a business domain | [Install](deployment/install.md) |
| Configure the access address, initial super administrator, authentication secrets, models, data connections, or optional extensions | [Configuration](deployment/configuration.md) |
| Check the current version, read service logs, back up data, and diagnose faults | [Operations](deployment/operations.md) |
| Publish a configuration package between domains on the same instance, or restore from a backup | [Domain configuration](deployment/operations.md#publish-and-restore-domain-configuration) |
| Update an existing deployment by pulling new images, or configure optional automatic updates | [Update deployment](deployment/operations.md#update-deployment) |
| Understand the monorepo layout, build locally, or find public images | [Build and release](deployment/build-and-release.md) |
| Run the local development stack (Node, Vite, Java data engine, full-stack dev) | [Local development](deployment/development.md) |
| Configure and publish per-type layouts for individual ontology objects | [Object views](capabilities/object-views.md) |
| Follow the product UI design specification, page architecture, and agent interaction patterns | [UI design](../design/DESIGN.md) / [Agent interactions](../design/AGENT-INTERACTIONS.md) |
| Upgrade existing schedules to unified task triggers before a release cutover | [Schedules upgrade](deployment/platform-schedules-upgrade.md) |

## Common product terms

Page navigation, skill documentation, and interface references all use the terms in the table below. Use it to look up the matching term across Chinese and English.

| English | 中文 | Page |
| --- | --- | --- |
| Personal workspace | 个人工作台 | [Apps and workbench](capabilities/apps-and-workbench.md#use-an-existing-application) |
| Application gallery | 应用广场 | [Apps and workbench](capabilities/apps-and-workbench.md#use-an-existing-application) |
| Agent platform | 智能体平台 | [Agents and skills](capabilities/agents-and-skills.md) |
| Dashboards | 仪表盘、看板 | [Apps and workbench](capabilities/apps-and-workbench.md) |
| Task triggers | 任务触发 | [Actions and workflows](capabilities/actions-and-workflows.md#schedule-work) |
| Object browser | 对象浏览器 | [Model and data](capabilities/model-and-data.md#connect-and-verify) |
| Agent Builder | 智能体构建 | [Agents and skills](capabilities/agents-and-skills.md#configure-the-task) |
| App builder | 应用构建 | [Apps and workbench](capabilities/apps-and-workbench.md#choose-the-authoring-reference) |
| Ontology manager | 本体管理器 | [Model and data](capabilities/model-and-data.md) |
| Operations diagnosis | 运维诊断 | [Agents and skills](capabilities/agents-and-skills.md#diagnose-a-run) |
| Permissions | 权限管理 | [Identity and access](capabilities/identity-and-access.md) |
| System settings | 系统设置 | [Configuration](deployment/configuration.md) |
| Ontology, object type, attribute, relation type | 本体、对象类型、属性、关系类型 | [Model and data](capabilities/model-and-data.md) |
| Data source | 数据源 | [Model and data](capabilities/model-and-data.md) |
| Data Q&A, business knowledge | 问数、业务知识 | [Query and metrics](capabilities/query-and-metrics.md) |
| Function, MetricView | 函数、指标视图（指标） | [Query and metrics](capabilities/query-and-metrics.md) |
| Action, workflow | 动作、工作流 | [Actions and workflows](capabilities/actions-and-workflows.md) |
| Platform scheduled task | 平台定时任务 | [Actions and workflows](capabilities/actions-and-workflows.md#schedule-work) |
| Domain, role, data permissions | 域、角色、数据权限 | [Identity and access](capabilities/identity-and-access.md) |
| Permission policy | 策略（权限策略） | [Identity and access](capabilities/identity-and-access.md#identify-the-required-grant) |
| Application, entry, panel | 应用、入口、面板 | [Apps and workbench](capabilities/apps-and-workbench.md) |
| Projection, component | 投影、组件 | [Apps and workbench](capabilities/apps-and-workbench.md#choose-the-authoring-reference) |
| Agent, skill, session | 智能体、技能、会话 | [Agents and skills](capabilities/agents-and-skills.md) |
