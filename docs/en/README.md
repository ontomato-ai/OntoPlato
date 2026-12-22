# OntoPlato Documentation

This directory is for Agents and implementation engineers using OntoPlato. If you are not sure where to start, find the page for the task at hand in the table below.

## Find documentation by task

| What you want to do | Start here |
| --- | --- |
| Explore ontology, traceable evidence, capability reuse and governance through a business question | [Guided introduction](manufacturing-demo.md) |
| Run a first read-only query on an existing instance and confirm an Agent can connect to the platform | [Quickstart](quickstart.md) |
| Understand the platform's overall layering, service responsibilities, data flows, deployment topology, and extension points | [Architecture](architecture.md) |
| Create a business model, connect a data source, adjust mappings, or import an ontology | [Model and data](capabilities/model-and-data.md) |
| Define a shared contract for multiple object types, implementation mappings, Interface queries, or action dispatch | [Model Interfaces](capabilities/model-and-data.md#model-interfaces) |
| Install or develop external data adapter plugins for additional data sources | [Data adapter plugins](capabilities/data-adapter-plugins.md) |
| Install or develop identity plugins for external password auth, redirect SSO, or directory sync | [Identity plugin development and installation](identity-plugins/development-and-install.md) |
| Connect a new coding Agent engine: develop and install an execution engine adapter and select it in an agent | [Execution engine adapter development and installation](capabilities/execution-engine-adapters.md) |
| Pack an application, component package, skill, identity plugin, data adapter, or execution engine adapter as a market package and submit it to a public or private source | [Make and submit market packages](capabilities/market-packages.md) |
| Inspect ontology structure, ask data questions in natural language, call a published metric, or deliver a dataset | [Query and metrics](capabilities/query-and-metrics.md) |
| Run a business action, orchestrate a workflow, or schedule automatic task runs | [Actions and workflows](capabilities/actions-and-workflows.md) |
| Look up members, roles, permission policies, and data permissions, or configure permissions with an Agent | [Identity and access](capabilities/identity-and-access.md) |
| Open existing applications and personal boards, or find app-building and SDK references | [Apps and workbench](capabilities/apps-and-workbench.md) |
| Configure agents, skills, and MCP, or investigate the logs and artifacts of a run | [Agents and skills](capabilities/agents-and-skills.md) |
| Choose how to connect an in-platform or external Agent, and locate interface contracts | [Interfaces](reference/interfaces.md) |
| Deploy a new instance with Docker Compose and GHCR images, sign in for the first time, and create a business domain | [Install OntoPlato](deployment/install.md) |
| Configure the access address, initial super administrator, authentication secrets, models, data sources, or optional extensions | [Configure OntoPlato](deployment/configuration.md) |
| Review the DataGov governance application, deployment, and verification | [DataGov integration](fusion/README.md) |
| Check the current version, read service logs, back up data, and diagnose faults | [Operations](deployment/operations.md) |
| Publish a configuration package between domains on the same instance, or restore from a backup | [Domain configuration](deployment/operations.md#publish-back-up-and-restore-domain-configuration) |
| Update an existing deployment by pulling new images, or configure optional automatic updates | [Update deployment](deployment/operations.md#update-the-deployment) |
| Understand the monorepo layout, build locally, or find public images | [Build and release](deployment/build-and-release.md) |
| Run the local development stack (Node, Vite, Java data engine, and one-command full-stack dev) | [Local development and builds](deployment/development.md) |
| View details of an individual ontology object, or configure custom detail panels and object views | [Configurable Object Views](capabilities/object-views.md) |
| Review Ontology-enhanced knowledge base (Episteme) document ingestion, ontology linking, retrieval, MCP, and governance interfaces | [Episteme Knowledge Interfaces](reference/episteme-kernel.md) |
| Walk through end-to-end demonstration and P0 acceptance for Ontology-enhanced knowledge base | [Episteme P0 Demonstration and Acceptance](capabilities/episteme-p0-demo.md) |
| Design or implement pages following the product UI design specification, page architecture, and agent interaction patterns | Repository `docs/design/DESIGN.md` / `docs/design/AGENT-INTERACTIONS.md` |
| Upgrade existing schedules to unified task triggers | [Upgrade existing schedules to unified task triggers](deployment/platform-schedules-upgrade.md) |
| Review OntoPlato 5.0 release changes, upgrade requirements, and incompatible changes | [OntoPlato 5.0 Release Notes](release-notes/5.0.md) |

## Common product terms

Page navigation, skill documentation, and interface references all use the terms in the table below. Use it to look up the matching term across Chinese and English.

| English | 中文 | Page |
| --- | --- | --- |
| Personal workspace | 个人工作台 | [Apps and workbench](capabilities/apps-and-workbench.md#use-existing-applications-and-personal-boards) |
| Application gallery | 应用广场 | [Apps and workbench](capabilities/apps-and-workbench.md#use-existing-applications-and-personal-boards) |
| Agent platform | 智能体平台 | [Agents and skills](capabilities/agents-and-skills.md) |
| Personal boards | 个人看板 | [Apps and workbench](capabilities/apps-and-workbench.md#use-existing-applications-and-personal-boards) |
| Task triggers | 任务触发 | [Actions and workflows](capabilities/actions-and-workflows.md#schedule-task-triggers) |
| Object browser | 对象浏览器 | [Model and data](capabilities/model-and-data.md#connect-a-data-source-import-and-verify) |
| Ontology-enhanced knowledge base | 本体增强知识库 | [Episteme Knowledge Interfaces](reference/episteme-kernel.md) |
| Agent Builder | 智能体构建 | [Agents and skills](capabilities/agents-and-skills.md#configure-agents-skills-and-mcp) |
| App builder | 应用构建 | [Apps and workbench](capabilities/apps-and-workbench.md#find-app-building-and-sdk-references) |
| Ontology manager | 本体管理器 | [Model and data](capabilities/model-and-data.md) |
| Quality diagnosis | 质量诊断 | [Agents and skills](capabilities/agents-and-skills.md#diagnose-a-run) |
| Permissions | 权限管理 | [Identity and access](capabilities/identity-and-access.md) |
| System settings | 系统设置 | [Configure OntoPlato](deployment/configuration.md) |
| Ontology, object type, attribute, relation type | 本体、对象类型、属性、关系类型 | [Model and data](capabilities/model-and-data.md) |
| Data source | 数据源 | [Model and data](capabilities/model-and-data.md) |
| Data Q&A, business knowledge | 问数、业务知识 | [Query and metrics](capabilities/query-and-metrics.md) |
| Function, MetricView | 函数、指标视图（指标） | [Query and metrics](capabilities/query-and-metrics.md) |
| Action, workflow | 动作、工作流 | [Actions and workflows](capabilities/actions-and-workflows.md) |
| Domain, role, data permissions | 域、角色、数据权限 | [Identity and access](capabilities/identity-and-access.md) |
| Permission policy | 策略（权限策略） | [Identity and access](capabilities/identity-and-access.md#identify-the-required-grant) |
| Application, entry, panel | 应用、入口、面板 | [Apps and workbench](capabilities/apps-and-workbench.md) |
| Projection, component | 投影、组件 | [Apps and workbench](capabilities/apps-and-workbench.md#find-app-building-and-sdk-references) |
| Agent, skill, session | 智能体、技能、会话 | [Agents and skills](capabilities/agents-and-skills.md) |
