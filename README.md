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
  <a href="#architecture">Architecture</a> ·
  <a href="#capabilities">Capabilities</a> ·
  <a href="docs/en/README.md">Documentation</a>
</p>

**OntoPlato** is an open-source enterprise ontology (semantic layer) and agent platform for engineering teams, delivery teams, and AI agents that need to govern business data, metric definitions, business actions, workflows, and access policies in one place. You define object types, attributes, relation types, MetricViews, Actions, and permission policies once over your existing data sources; people, in-platform agents, external coding agents, and panel applications all work against that same model, while the platform centrally enforces permissions and formally reruns data retrieval—eliminating inconsistent definitions across entry points, fragile access controls, and repeated app rebuilds.

## Why OntoPlato

When agents and applications query raw tables directly, every entry point has to re-guess business meaning and re-implement access control. OntoPlato brings an ontology, sandboxed agents, and centralized server-side authorization together:

- **One semantic layer instead of repeated guesswork.** Object types, attributes, relation types, Business knowledge, MetricViews, and Actions are modeled once over existing data sources without modifying underlying tables, so the web UI, agents, and external callers share the same definitions.
- **Unified permission enforcement on every path.** The ontology service (`data-engine`) is the sole authorization authority for management operations, entry/object access, and row/column data permissions—rows are filtered before querying and unauthorized columns are masked at the output boundary across users, agents, panels, APIs, and MCP clients.
- **Verifiable retrieval, not opaque answers.** Agent scripts and code run inside an isolated sandbox (`nsjail` + `seccomp`); for data questions, the platform reuses published MetricViews or delegates to the **Data retrieval agent**, then formally reruns the finalized DSL or Python recipe under the caller's real permissions to deliver a verifiable dataset and execution receipt (once the reply cites the dataset, an asynchronous quality check reviews the recipe that produced it).
- **Extensible without forking the platform.** Separating the platform foundation from upper-layer business assets—via Java SPI data adapter and identity plugins, 20 bilingual Agent Skills, SDK panels/component packages, and bidirectional MCP—lets teams adapt to enterprise systems and build tailored apps without modifying product source code.

## Architecture

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/architecture-dark.en.svg">
    <img src="docs/assets/architecture-light.en.svg" alt="OntoPlato runtime services and call architecture" width="960">
  </picture>
</p>

- **Service boundaries.** `gateway` (Nginx) is the sole network-facing HTTP entry point; `workbench` (Node.js + Vue 3) serves the unified browser UI, panels, dashboards, skill catalog, and published MCP endpoints; `data-engine` (Java) owns semantic models, multi-source query compilation, formal reruns, triggers, plugins, and sole authorization enforcement; `agent-runtime` (Node.js + Python) runs the model–tool loop in an `nsjail`/`seccomp` sandbox with a dedicated LiteLLM model gateway; optional `praxis` advances workflow runs via a per-domain append-only event ledger.
- **Four conceptual ontology layers per domain.** Beyond the platform kernel (global accounts, sessions, credentials, model registry, skill catalog), each isolated business domain organizes assets into **Facts** (object types, attributes, relations, organizations), **Capabilities** (MetricViews, Functions, Actions, workflows, Task triggers, Skills, Business knowledge), **Governance** (roles, management/entry/object/data permission policies), and **Products** (base components, projections, panels, applications, agents, dashboards).
- **No cross-table reads and strict storage ownership.** Services collaborate exclusively through APIs over a private container network on a shared `PostgreSQL 18` (`pgvector`) instance split by database and schema: full conversation histories and file artifacts stay in `agent-runtime`, interactive indexes and UI assets stay in `workbench`, and semantic models, permissions, and retrieval receipts stay in `data-engine`.
- **On-demand extensions and deployment boundaries.** Four core application images plus PostgreSQL 18 are enough to start up, sign in, and create domains; external chat/embedding models, business data sources, plugins, `praxis`, and external MCP are enabled as needed. Public delivery targets single-host Docker Compose (`amd64` / `arm64`), and `agent-runtime` is currently a single-instance architecture.

See [Architecture](docs/en/architecture.md) for end-to-end data flows, security boundaries, and the full technology stack.

## Example: From Ontology to Governed Answer

In OntoPlato, a domain's schema and mappings are captured as an **ontomap** JSON document—each object type maps to a real table or collection, and each relationship carries a directional predicate. An abridged example:

```json
{
  "datasetDesc": "Employees and departments",
  "classList": ["dept", "emp"],
  "classDefs": [
    {
      "name": "dept",
      "showName": "Department",
      "desc": "A department within the organization",
      "attrs": [
        { "name": "id", "showName": "ID", "desc": "Department primary key", "type": "varchar", "bizzKey": true, "enable": true, "primaryKey": true },
        { "name": "name", "showName": "Name", "desc": "Department name", "type": "varchar", "bizzKey": true, "enable": true, "primaryKey": false }
      ]
    },
    {
      "name": "emp",
      "showName": "Employee",
      "desc": "An active employee",
      "attrs": [
        { "name": "id", "showName": "ID", "desc": "Employee primary key", "type": "varchar", "bizzKey": true, "enable": true, "primaryKey": true },
        { "name": "dept_id", "showName": "Department", "desc": "Department ID", "type": "varchar", "bizzKey": false, "enable": true, "primaryKey": false },
        { "name": "age", "showName": "Age", "desc": "Age in years", "type": "int", "bizzKey": false, "enable": true, "primaryKey": false }
      ]
    }
  ],
  "relationshipDefs": {
    "emp_belongs_to_dept": {
      "fromClass": "emp",
      "toClass": "dept",
      "type": "fk",
      "desc": "belongs to",
      "fromField": "dept_id",
      "toField": "id"
    }
  }
}
```

You rarely write this by hand—model visually in **Ontology manager** or have an agent inspect your database and draft the ontomap with `ontoplato-model-builder` without changing any source table. Once modeled, one business question (such as *"Show employee headcount by department"*) flows through the same governance loop everywhere:

1. **Permission scoping.** `data-engine` verifies the caller's domain role, intersects it with any agent-level data scope, filters rows before querying, and enforces column permissions at the output boundary.
2. **Metric reuse or verified rerun.** In **Agent platform** (or over `ontoplato-analyst` / `/mcp/analysis-agents`), the agent checks published **MetricViews** and approved **Business knowledge** first; for ad-hoc analysis, it delegates to the **Data retrieval agent**, which submits a DSL or Python recipe that `data-engine` formally reruns under the caller's real permissions to issue a verifiable dataset and execution receipt.
3. **Reuse across every surface.** The exact same ontology and published MetricViews power **Dashboards**, **Object browser**, custom **Configurable Object Views**, **Actions**, and external API/MCP integrations under one set of rules.

## Capabilities

- **[Model and data](docs/en/capabilities/model-and-data.md)** — Map object types, attributes, relations, and vector attachments onto 12 built-in data adapters (PostgreSQL, MySQL, SQL Server, GaussDB, ClickHouse, DuckDB, MongoDB, ArangoDB, Neo4j, Elasticsearch, OpenSearch, M3) with single- or multi-source routing (M3 cannot join multi-source; GaussDB is currently read-only) without modifying underlying tables.
- **[Data adapter plugins](docs/en/capabilities/data-adapter-plugins.md)** — Load external data adapters (official Dameng, IBM DB2, and Oracle adapters live in [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins), or build custom ones) from isolated Java SPI JAR directories without modifying product images.
- **[Query and metrics](docs/en/capabilities/query-and-metrics.md)** — Inspect ontology schemas and run DSL queries, ask natural-language data questions with formal server-side reruns and asynchronous quality checks, reuse published MetricViews and Functions, and govern approved Business knowledge.
- **[Actions and workflows](docs/en/capabilities/actions-and-workflows.md)** — Run permission-checked write Actions, orchestrate multi-step workflows via the optional `praxis` runtime (`fixed` and `human` steps through runtime APIs; model-decider steps and built-in approval pages are not yet supported), and schedule automated runs with unified Task triggers.
- **[Identity and access](docs/en/capabilities/identity-and-access.md)** — Isolate business assets per domain and centrally enforce management operations, entry/object policies, organizational sharing, and row/column data permissions on every user, agent, and API call.
- **[Identity plugins](docs/en/identity-plugins/development-and-install.md)** — Extend local login with external password auth, redirect SSO (such as CAS, OIDC, OAuth2, WeCom), and directory sync via Java SPI plugins (official standard LDAP and WeCom plugins live in [`ontomato-ai/ontoplato-plugins`](https://github.com/ontomato-ai/ontoplato-plugins)).
- **[Apps and workbench](docs/en/capabilities/apps-and-workbench.md)** — Bring together Personal workspace, Application gallery, MetricView-backed Dashboards, and SDK-assembled panels and applications in one unified browser UI.
- **[Configurable Object Views](docs/en/capabilities/object-views.md)** — Bind custom product-layer detail panels—combining attributes, linked objects, published MetricViews, and Actions—to individual object types with strict server-side permission checks.
- **[Agents and skills](docs/en/capabilities/agents-and-skills.md)** — Configure preset and custom agents with scoped delegation, 20 bilingual official skills plus custom domain skills, inbound/outbound MCP servers, and built-in Operations diagnosis (`/ops`).
- **[Interfaces](docs/en/reference/interfaces.md)** — Integrate external agents and systems through skill CLIs, ontology HTTP APIs, and stateless Streamable HTTP MCP endpoints (`/mcp/analysis-agents`, `/mcp/ops-agent`) authenticated with domain API keys or sign-in tokens.

## Get Started

OntoPlato publishes multi-architecture (`amd64` / `arm64`) container images (`ghcr.io/ontomato-ai/ontoplato-{workbench,data-engine,agent-runtime,gateway,praxis}`) with a single-host Docker Compose stack exposing only `gateway` (default port `3000`). Pin an explicit release tag such as `5.0.0` paired with the matching git tag for routine deployments; moving channels are `latest` (`main` formal releases), `rc` (`release/*` release candidates), and `dev` (`develop`).

- **[Guided introduction](docs/en/manufacturing-demo.md)** — Start here to explore ontology modeling, traceable evidence, capability reuse and permission governance through a complete business question, from data to trusted action.
- **[Install OntoPlato](docs/en/deployment/install.md)** — Deploy with Docker Compose, sign in as `superAdmin`, and create your first business domain.
- **[Configure OntoPlato](docs/en/deployment/configuration.md)** — Set up access addresses, authentication secrets, model providers, data sources, and optional `praxis` or plugins.
- **[Quickstart](docs/en/quickstart.md)** — Connect `ontoplato-query` to a configured domain and complete your first read-only ontology verification.
- **[OntoPlato 5.0 Release Notes](docs/en/release-notes/5.0.md)** & **[Operations](docs/en/deployment/operations.md)** — Check 5.0.0 upgrade requirements (4.1.x deployments require dedicated offline migration), backup rules, and routine updates.

## Agent Skills

OntoPlato maintains all **20 official `ontoplato-*` Agent Skills** in [`skills/`](skills/README.md) with Chinese (`skills/zh/`) and English (`skills/en/`) parity—the exact same files power both in-platform agents and external coding agents (external skill scripts require **Node.js 24+**). Export version-matched skill ZIPs directly from **Ontology manager → Capabilities → Skill** on your running instance (recommended, especially when bundled dependencies such as `ontoplato-report` PPTX rendering are needed), or install via the `skills` CLI and browse the full catalog in [`skills/README.md`](skills/README.md).

## Documentation

Full bilingual documentation for operators, developers, and AI agents lives in [`docs/`](docs/README.md):

- **Index**: [English Documentation](docs/en/README.md) · [简体中文文档](docs/zh/README.md) · [Language Index](docs/README.md)
- **Deploy & operate**: [Install OntoPlato](docs/en/deployment/install.md) · [Configure OntoPlato](docs/en/deployment/configuration.md) · [Operations](docs/en/deployment/operations.md) · [OntoPlato 5.0 Release Notes](docs/en/release-notes/5.0.md)
- **Architecture & reference**: [Architecture](docs/en/architecture.md) · [Quickstart](docs/en/quickstart.md) · [Interfaces](docs/en/reference/interfaces.md) · [Official Plugins](https://github.com/ontomato-ai/ontoplato-plugins)
- **Develop & build**: [Local Development](docs/en/deployment/development.md) · [Build and Release](docs/en/deployment/build-and-release.md)

## Contributing

- **Questions, ideas, bug reports, and feature proposals**: [GitHub Issues](https://github.com/ontomato-ai/OntoPlato/issues)
- **Contribution guide, test rules, and contributor terms**: [`CONTRIBUTING.md`](CONTRIBUTING.md)
- **Local development and container builds**: [Local Development](docs/en/deployment/development.md) · [Build and Release](docs/en/deployment/build-and-release.md)

## Security

Do not report security vulnerabilities in public issues, discussions, or pull requests. Report them privately through this repository's **Security → Report a vulnerability** tab as described in [`SECURITY.md`](SECURITY.md).

## License

The entire OntoPlato repository is licensed under a modified Apache License 2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE) for full terms and conditions. The earlier Ontomato core was previously developed and published under the Apache License 2.0 in [`ontomato-ai/Ontomato`](https://github.com/ontomato-ai/Ontomato); versions published there remain available under that license.
