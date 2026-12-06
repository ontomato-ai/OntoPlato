<p align="center">
  <img src="apps/workbench/web/public/ontoplato-mark.svg" alt="OntoPlato" width="96">
</p>

<h1 align="center">OntoPlato</h1>

<p align="center">
  <b>One enterprise ontology. Agents that answer, act, and respect every permission.</b>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Modified%20Apache%202.0-0aaeb2" alt="License: Modified Apache 2.0"></a>
  <a href="https://github.com/ontomato-ai/OntoPlato/tags"><img src="https://img.shields.io/github/v/tag/ontomato-ai/OntoPlato?include_prereleases&label=version&color=0869ed" alt="Version"></a>
  <a href="docs/en/deployment/install.md"><img src="https://img.shields.io/badge/docker-amd64%20%7C%20arm64-28bd70" alt="Docker: amd64 | arm64"></a>
</p>

<p align="center">
  <a href="README.md">English</a> ·
  <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <a href="#get-started">Get Started</a> ·
  <a href="#how-it-works">How It Works</a> ·
  <a href="#capabilities">Capabilities</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="docs/en/README.md">Documentation</a>
</p>

**OntoPlato** is an open-source enterprise ontology (semantic layer) and agent platform. It organizes business objects, metric definitions, actions and access policies over existing data sources so people, agents and applications work with the same business meaning and permissions.

It is built for engineering teams, delivery teams and application builders connecting AI to enterprise data and operations. The platform provides a shared foundation for understanding data, verifying answers, performing controlled actions and delivering business applications.

## Why OntoPlato

- **Shared business meaning**: Define objects, relationships and business knowledge over existing sources, then reuse metrics and actions across entry points instead of implementing definitions repeatedly.
- **Traceable answers**: Reuse published metrics or have the Data retrieval agent submit a DSL / Python recipe for a formal rerun, producing a dataset and execution receipt for inspecting sources, scope and calculations.
- **Server-side permissions**: Organize assets by domain and centrally enforce management operations, entry/object access and row/column data permissions. Agents and external interfaces follow the same rules.
- **Reusable business capabilities**: Use the ontology and calculations in chat, object details, dashboards and applications; extend them through skills, the SDK, plugins and MCP.

## Get Started

**For a first installation, follow “deploy an instance → prepare a domain → explore a complete business question.”** If you already have a working instance and sample domain, start at step 3.

| Step | Guide | Outcome |
| --- | --- | --- |
| 1. Start the platform | [Install OntoPlato](docs/en/deployment/install.md) | Deploy the Docker Compose services, sign in and create an isolated business domain |
| 2. Prepare data and models | [Configure OntoPlato](docs/en/deployment/configuration.md) | Configure domain models and data sources; the next guide also provides fictional sample data for a first experience |
| 3. Explore the core design | [Guided introduction](docs/en/manufacturing-demo.md) | Follow a business question through ontology, traceable evidence, capability reuse and governance, then save a reusable business entry point |

The introduction includes a reproducible manufacturing sample and administrator setup instructions, so you do not need to connect real business data first. All sample data is fictional. You must configure a model service; model calls may incur costs.

For a different goal, go directly to the relevant path:

- **Verify external Agent access to an existing domain**: Follow [Connection and first query](docs/en/quickstart.md) to inspect the schema and run a read-only query with `ontoplato-query`.
- **Contribute to the source**: Set up [Local development](docs/en/deployment/development.md) and read the [contribution guide](CONTRIBUTING.md).
- **Maintain or upgrade an installation**: Read [Operations](docs/en/deployment/operations.md) and the [release notes](docs/en/release-notes/5.0.md).

<a id="example-from-ontology-to-governed-answer"></a>

## How It Works

A question such as “Is business growth healthy?” can become a reusable business capability through the following path:

1. **Organize business facts**: Map orders, customers, products and relationships to existing sources and define terminology and metric scope. Ontology modeling does not change source table structures.
2. **Produce a verifiable answer**: The agent reuses published metrics or delegates exploration to the Data retrieval agent. The platform formally reruns the final recipe under the caller's actual permissions and returns a dataset and execution receipt.
3. **Preserve and reuse capabilities**: Reviewed metrics and actions serve multiple entry points. Chat, object details, dashboards and applications share their business definitions.
4. **Act within authorization boundaries**: The platform checks targets, permissions and execution conditions, follows the applicable confirmation flow and records execution results.

Formal datasets and execution receipts support verification of data retrieval. Model-written conclusions still need review. Asynchronous quality checks assess how well a recipe matches a question; they are not independent proof of business conclusions.

## Capabilities

| Capability | Purpose | Guide |
| --- | --- | --- |
| Ontology and data access | Define objects, attributes, relationships and business knowledge over existing sources | [Model and data](docs/en/capabilities/model-and-data.md) |
| Queries and metrics | Natural-language queries, formal datasets, metric reuse and candidate review | [Query and metrics](docs/en/capabilities/query-and-metrics.md) |
| Actions and processes | Controlled writes, workflows and scheduled tasks | [Actions and workflows](docs/en/capabilities/actions-and-workflows.md) |
| Permission governance | Domain isolation, roles, entry grants and row/column data permissions | [Identity and access](docs/en/capabilities/identity-and-access.md) |
| Applications and workspace | Personal workspace, dashboards, panels and business applications | [Apps and workbench](docs/en/capabilities/apps-and-workbench.md) |
| Object details | Combine attributes, related objects, metrics and actions around a business object | [Configurable Object Views](docs/en/capabilities/object-views.md) |
| Agents and skills | Configure agents, delegation scope, domain skills and MCP tools | [Agents and skills](docs/en/capabilities/agents-and-skills.md) |

## Architecture

Each business domain organizes assets into facts, capabilities, governance and products: facts describe objects and relationships, capabilities define calculations and actions, governance constrains access, and products provide entry points for people and agents. The diagram shows the runtime service responsibilities.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.en.svg">
    <img src="docs/assets/architecture-light.en.svg" alt="OntoPlato runtime services and call architecture" width="960">
  </picture>
</p>

| Service | Responsibility |
| --- | --- |
| `gateway` | Unified network entry point and request routing |
| `workbench` | Browser workspace, chat entry points, panels, applications and interactive assets |
| `data-engine` | Ontology, data access, authorization, formal reruns and task triggers |
| `agent-runtime` | Agent execution, isolated sandbox, model calls, sessions and file artifacts |
| `praxis` (optional) | Workflow progression and execution event records |

The standard deployment uses single-host Docker Compose on `amd64` or `arm64`, with PostgreSQL 18 and `pgvector`. The four core application services and database can start first; models, business data sources and extensions are configured as needed. `agent-runtime` currently uses a single-instance architecture. Workflow execution requires optional Praxis; see its guide for current capabilities and limits.

Use fixed image versions paired with source tags for production or stable testing. `latest`, `rc` and `dev` are rolling channels for formal releases, release candidates and daily development respectively. See [Architecture](docs/en/architecture.md) for service communication, data ownership and ontology layers, and [Installation](docs/en/deployment/install.md) for deployment requirements.

<a id="agent-skills"></a>

## Extension and Integration

- **Agent Skills**: In-platform and external agents share the same bilingual skills. Prefer exporting a complete, version-matched package from the running instance; see the [skill catalog](skills/README.md).
- **API and MCP**: Let external agents and systems call platform capabilities under domain identity and permission constraints; see [Interfaces](docs/en/reference/interfaces.md).
- **Data adapters**: Use built-in relational, document, search and graph database adapters, or extend through Java SPI. Query, writeback and multi-source support differ by adapter; see [Data adapter plugins](docs/en/capabilities/data-adapter-plugins.md).
- **Identity integration**: Connect external password authentication, single sign-on and directory synchronization through [Identity plugins](docs/en/identity-plugins/development-and-install.md). Official extensions live in the [plugin repository](https://github.com/ontomato-ai/ontoplato-plugins).

## Documentation

[English documentation](docs/en/README.md) and [中文文档](docs/zh/README.md) provide task-oriented operational guides and interface references.

| Goal | Guide |
| --- | --- |
| Understand the product and complete a first experience | [Guided introduction](docs/en/manufacturing-demo.md) |
| Understand architecture and design boundaries | [Architecture](docs/en/architecture.md) |
| Deploy, configure and maintain | [Installation](docs/en/deployment/install.md) · [Configuration](docs/en/deployment/configuration.md) · [Operations](docs/en/deployment/operations.md) |
| Develop, build and publish | [Local development](docs/en/deployment/development.md) · [Build and release](docs/en/deployment/build-and-release.md) |

## Contributing

- **Questions, ideas, bug reports, and feature proposals**: [GitHub Issues](https://github.com/ontomato-ai/OntoPlato/issues)
- **Contribution guide, test rules, and contributor terms**: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Local development and container builds**: [Local Development](docs/en/deployment/development.md) · [Build and Release](docs/en/deployment/build-and-release.md)

## Security

Do not report security vulnerabilities in public issues, discussions, or pull requests. Report them privately through this repository's **Security → Report a vulnerability** tab as described in [`SECURITY.md`](SECURITY.md).

## License

The entire OntoPlato repository is licensed under a modified Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE) for full terms and conditions. The earlier Ontomato core was previously developed and published under the Apache License 2.0 in [`ontomato-ai/Ontomato`](https://github.com/ontomato-ai/Ontomato); versions published there remain available under that license.
