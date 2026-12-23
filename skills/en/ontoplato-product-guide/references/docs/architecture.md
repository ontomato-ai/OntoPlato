# Architecture

## Overview

OntoPlato is an enterprise ontology (semantic layer) and agent platform. It captures business objects, metric definitions, business actions, workflows, and permission policies in a unified semantic layer, where the platform centrally makes **authorization decisions** (determining whether the current identity can perform an operation and which rows and columns it may read or write) and formally reruns data retrieval—solving inconsistent metric definitions across entry points and fragile access controls. At the same time, it separates the platform foundation from upper-layer applications so delivery and customer teams can continuously build tailored applications with plugins, skills, and panels without modifying product source code.

**Architecture at a glance:**

- **Service boundaries**: the workbench handles user interaction; the ontology service owns data and authorization; the Agent runtime executes agents (scripts and code run inside an isolated sandbox, external MCP tools run on their own servers, and model requests go through a dedicated model gateway).
- **Data Q&A paths**: a user's question can reuse a published MetricView directly, or **delegate** (assign a specialized sub-task and collect its result) on demand to the ontology service's Data retrieval agent, which delivers a verifiable dataset after a formal server-side rerun.
- **Startup and optional capabilities**: 4 core application images plus 1 PostgreSQL 18 instance (with `pgvector`) are enough to start up, sign in, and create domains; external chat and embedding models are configured when data Q&A and semantic retrieval are needed, while business data sources, plugins, the workflow execution plane (Praxis), external MCP servers, and email notifications are all enabled on demand.

## Overall Architecture and Service Boundaries

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/architecture-dark.en.svg">
  <img alt="OntoPlato runtime services and call architecture" src="../assets/architecture-light.en.svg">
</picture>

### Service Responsibilities, Call Directions, and Data Ownership

Services never read one another's tables directly; they collaborate exclusively through APIs, with actual call directions as shown above:

- **Unified Gateway (Nginx)**: the sole network-facing HTTP entry point. It routes traffic by ownership, proxies real-time Server-Sent Events (SSE), and blocks internal service endpoints. Before forwarding to an application entry, it verifies admission and routing targets with the ontology service.
- **Workbench Service ⇄ Ontology Service**: the workbench serves the unified browser frontend (Personal workspace, agents, Ontology manager, Dashboards, Task triggers, App builder, Quality diagnosis, and System settings), panels/component packages, the skill catalog, and published MCP endpoints; authentication, ontology reads/writes, and authorization decisions all call the ontology service. When a scheduled trigger needs to run a workbench-hosted capability such as an agent, the ontology service calls back into the workbench.
- **Core Services ⇄ Independent Execution Layer**: both the workbench and the ontology service act as hosts calling the **Agent Runtime** (whose container also runs an isolated LiteLLM model gateway and a tool sandbox); scripts inside the sandbox call back to their host using only scoped credentials. When the optional **workflow execution plane (Praxis)** is enabled for a site, the workbench proxies its external APIs and the ontology service starts workflow runs on trigger; as Praxis advances steps, it calls back to the ontology service through the unified gateway by default for member authentication and business action write-backs (offline steps that must exchange internal credentials for a declared member connect directly to the ontology service's internal address).

**Storage ownership for conversations and business data** is separated into full records, business indexes, and derived snapshots:

- **Agent Runtime**: owns the full conversation message history, run events, tool calls, workspaces, and file artifacts.
- **Workbench Service**: owns business indexes and interactive assets (session ownership, turn indexes, agent definitions, feedback, memory preferences, dashboards, panels, and component packages), and stores the first user message verbatim as the session title.
- **Ontology Service**: owns semantic models, permissions, retrieval records, dataset metadata, quality checks, and trigger records, and freezes a snapshot of the user's original question at retrieval admission for retrieval and quality-check verification.

### Conceptual Business Layering

Unlike the runtime process split, conceptual modeling first distinguishes the **platform kernel** (product-defined infrastructure: accounts and sessions, credentials, entry admission, scheduled triggering, audit logs, model registry, and skill catalog) from the **business ontology** (customer business assets organized by **domain**—an isolated data and governance space within the platform, typically corresponding to a business line or project). The business ontology has four layers:

| Layer | Question it answers | Primary objects | Modeling boundary |
| --- | --- | --- | --- |
| Fact layer | What exists in the enterprise and what is its current state? | Object types, attributes, relationships, instance data; organizations, positions, and assignments | Describes objective facts only; embeds no calculation or permission rules |
| Capability layer | How to compute, how to change, and by what steps? | MetricViews, Functions, business Actions, workflows, task triggers, skills, business knowledge | Centralizes definitions and write logic for upper layers to reference |
| Governance layer | Who can use which capabilities and touch which data? | Roles, interface permission policies (by function group), entry and object policies, row/column data permissions, organizational sharing | Centrally adjudicated by the ontology service; other services delegate or display |
| Product layer | How to present and operate? | Base components, **projections** (UI units binding a component to a specific object or operation), panels, applications, agent definitions, dashboards | Spans workbench assets and frontend rendering; reshaping UI never loses semantics |

These four layers constrain **modeling dependency direction among business assets** (Product references Capability, Capability operates on Fact, and Governance constrains the other three); they are not the same as runtime service communication paths.

## Key Business Flows

### Flow 1: Natural-Language Data Q&A in Conversation

Data Q&A splits **exploration** from **formal delivery** into two stages so final numbers remain verifiable and permission-bound:

1. **Authentication and scope narrowing**: the workbench verifies identity with the ontology service, intersects the user's permissions with the agent's configured data scope to form the accessible object scope for this turn (narrowing only, never widening), and hands the main agent run to the Agent Runtime.
2. **Metric reuse or delegation to the Data retrieval agent**: the main agent can first recall and reuse a published MetricView. When ad-hoc analysis is needed, it delegates the full question to the ontology service's **Data retrieval** agent according to its delegation allowlist, automatically bringing in relevant approved business knowledge and the frozen snapshot of the user's original question.
3. **Authorized exploration and non-blocking clarification**: the Data retrieval agent explores schemas and samples inside the sandbox; exploration queries are filtered under the user's permissions before returning to the agent. When a definition ambiguity arises, the Data retrieval agent sends a non-blocking question to the main agent along with its stated default assumption and keeps computing under that default; if the main agent cannot answer on the user's behalf, it prompts the user above the input box without stalling the turn.
4. **Formal rerun and receipt verification**: the Data retrieval agent submits its final query logic package (recipe)—preferring pure ontology query DSL, and submitting a multi-file Python package only for calculations DSL cannot express. **The ontology service reruns the recipe under the current user's real permissions and issues a formal execution receipt**: controlled Python may use raw values within the authorized row scope for aggregation, and the final output is adjudicated for column visibility and masking by **column lineage** (which object attributes each result column derives from and by what computation). The formal dataset is written to an artifact file with a recorded digest. **The execution receipt and file digest verify the formal dataset** (confirming it was produced by the ontology service's permission-enforced rerun and has not been tampered with; ordinary file artifact reads do not undergo the same verification). Models can still misstate or misread numbers in prose replies; exact figures and definitions should always be taken from the formal dataset and its recipe.
5. **Asynchronous programmatic quality check and candidate metric capture**: once the main agent finishes the turn **normally** and its final reply references a formal dataset, the workbench notifies the ontology service to run an asynchronous quality check comparing the **frozen recipe that produced the data** against the frozen user question, producing a verdict, score, and suggested rephrasing without blocking the answer display. Candidate capture is evaluated on the **entire set of adopted recipes in that turn**: only when the score meets the threshold and none of the adopted recipes uses a published metric does a background job rewrite them into a read-only Function and a pending-review MetricView candidate (mixing custom recipes with published metrics still runs quality checks, but skips candidate capture). Candidates enter future metric recall only after administrator review and publication; routine Q&A can also deliver one-off query results directly.

### Flow 2: Agent-Assisted Page Operations Alongside Conversation

1. **Preconditions and observation**: page assistance applies only to panel pages displayed side by side with a conversation in a live bound context, and requires the agent to have the platform's "Page Operator" skill enabled. User messages automatically carry the current page placement and selections reported by the panel. The agent fetches the generated **page description** on demand to learn available projections, operations, and conventions, while **live form values and unsaved state** must be actively read via the observation tool.
2. **Authorized reads and draft form filling**: the agent inherits the signed-in user's permissions when reading page-bound data; form filling writes only highlighted drafts in the browser form and never persists directly to the database.
3. **Intent confirmation and dispatch**: saving or invoking a business operation uses the exact same "prepare intent → dispatch execution" pipeline as a human click. The server validates and freezes the intent; write operations send a confirmation prompt to the initiating user's own session by default, and proceed only after a human explicitly clicks to execute (free-text replies, timeouts, or parent-agent answers do not count). If the user edits the form or navigates away while confirmation is pending, the intent is invalidated. **Exception**: the root session owner may disable "confirm before execution" in session settings (full-auto mode, unavailable in preview mode); even then, form filling still writes only a draft and an explicit save operation is required. Once confirmed or exempted, the server **atomically claims the dispatch token** to prevent duplicate submissions, though the underlying business call can still fail or end with an unknown outcome; batch operations return per-item results without automatic replay.

### Flow 3: Unattended Schedule/Event Triggers and Workflow Execution

1. **Unified task triggers**: the ontology service starts actions, workflows, application capabilities, or AgentMailbox from a timetable, manual request, or external event. Event ingress supports HTTP, Kafka, RabbitMQ, ActiveMQ, and platform domain/Agent signals; HTTP and MQ share the CloudEvents 1.0 envelope. `id` is the idempotency key, while `orderingKey` and `maxConcurrency` control ordering and concurrency for one Trigger. MQ brokers and credentials belong to the user side; the product supplies adapters only.
2. **Definition and execution are separate**: publishing freezes the definition graph and capability snapshot. A new Run uses that snapshot, and later edits do not affect started Runs. Praxis creates NodeInstance, WorkItem, NodeTransition, Artifact, and Case records and handles conditional routing, parallel joins, per-item expansion, and business rework.
3. **Assignment and execution identity are separate**: a node declares `eligible`, expansion, multiplicity, and completion policy, and the runtime creates one or more WorkItems. Human assignees use their own credentials; services and background workers exchange a domain and subject for an internal credential; an Agent can select an assignee, perform a WorkItem directly, or enter `waiting_input` and resume from its original Agent session. Trigger executor is the launch identity, while the workflow requester/actor is the business owner.
4. **Maintenance and inspection**: the Workflow page shows the published or draft directed graph, opens node and transition details, and publishes drafts. The Trigger page keeps definitions read-only and allows enable/disable. An Agent with the `process_admin` capability uses the Skill/API to create, modify, and delete definitions. Activation still generates or refreshes inbox and record-detail MetricViews when a run contract is present; generation failure returns a warning without blocking activation.

## Data, Ontology, and Security Permission Model

### Ontology Mapping and Data Source Capability Boundaries

Each object type binds a single enabled text primary key, mapping classes, attributes, and relationships to physical tables, collections, or graph structures; ontology edits modify metadata only and never alter underlying physical schemas. Queries are protected by working-set and output row limits and return explicit truncation flags when clipped. Business knowledge, metrics, and actions all support vector retrieval isolated by domain and embedding dimension (changing the embedding model or dimension requires rebuilding the domain's vector index).

The platform ships with 13 built-in adapters (PostgreSQL, MySQL, SQL Server, GaussDB, ClickHouse, DuckDB, MongoDB, Elasticsearch, OpenSearch, Neo4j, ArangoDB, M3, TDengine) and supports external plugins, with distinct conditions for **connecting, querying, and writing back**:

- **Multi-source routing**: a single domain can configure multiple data sources routed by object class, but a single step cannot implicitly span sources, and **M3 cannot participate in a multi-source configuration**; each source must be connectivity-tested separately.
- **Write-back and action sandboxes**: most built-in adapters support business write-backs and action sandboxes, but not all—built-in **GaussDB** and **TDengine** currently support queries only and do not support write-backs or action sandboxes; sources marked read-only in a multi-source setup likewise provide no write sandbox.
- **Full-text and time-series conditions**: native full-text search is supported only on Elasticsearch, OpenSearch, MongoDB, Neo4j, and ArangoDB (relational databases rewrite it into substring matching over authorized text columns); time-series conditions are supported only on **M3**; unsupported conditions fail with explicit errors.

### Multi-Domain Isolation, Permission Boundaries, and Runtime Security

- **Multi-domain isolation and known boundary**: accounts are global, while domain membership, ontology models, business data, knowledge, model configurations, and run history are isolated per current domain, with domain ownership verified on normal APIs. **Known boundary**: the download endpoint for vector attachments linked to business objects currently requires no sign-in and does not check domain ownership, so its download URL must not be treated as a cross-domain isolation boundary.
- **Unified authorization authority and channel differences**: the ontology service adjudicates interface permissions (granted by owner-declared function group at View or Change level, with Change satisfying View in mixed groups), entry/object policies, and business data permissions (class scope, pre-query row filtering so unauthorized rows never enter aggregations, post-query column adjudication by field lineage, and organizational sharing). Every channel shares this identity and data-permission model, while **executable capability is bounded by the entry channel**: UI pages are narrowed by application admission and agent class scopes; published operations MCP is restricted to read-only diagnosis using the caller's own identity; scheduled background agents may configure a separate execution identity.
- **Execution sandbox and frontend trust boundary**:
  - **Backend sandbox**: inside the Agent Runtime container, tool and code execution is isolated with `nsjail`, a dedicated non-root UID, and `seccomp`; host AppArmor or SELinux policies are enabled automatically by the deployment preflight script based on host support, falling back to the default `no-new-privileges` profile when neither is active. Model API keys, external MCP headers, and callback credentials never enter the model context.
  - **Frontend trust boundary**: model-generated HTML artifacts in conversations render inside a restricted sandboxed iframe (scripts only, no same-origin access, unable to read platform sessions). Product-layer panels and author-registered component code mount directly in the platform page and share the SDK; they are currently intended for trusted authors such as platform and delivery teams rather than as an isolation sandbox for untrusted third-party code (business API calls are still authorized per request by their owning service).

## Extensibility

| Extension point | What it extends | Integration mechanism and boundaries |
| --- | --- | --- |
| Data adapter plugins | Connect data sources not built in (public plugin repo provides Dameng, DB2, Oracle; custom adapters supported) | Placed in an isolated subdirectory under the deployment directory; loaded by the ontology service via Java SPI and an isolated classloader with API version checks; incompatible plugins are skipped individually |
| Identity plugins | External password auth (public plugin repo provides standard LDAP), redirect SSO (CAS / OIDC / OAuth2), and directory sync | Shares Java SPI, isolated classloaders, and version checks; registered via site manifest; credentials stay in environment variables and are never echoed in UI or errors |
| Skills | Package procedures and scripts for querying, modeling, analysis, governance, app building, and more | Ships with bilingual official skills (see `skills/README.md` in this repository for the full catalog) plus custom domain uploads and version pinning; the same standard skill directories can be installed directly into external coding Agents |
| Applications, panels, and component packages | Assemble tailored business pages, dashboards, and third-party components, or integrate external system entries | Assembled as "base component → projection → panel → application", supporting platform-hosted, externally integrated, and external-link entries. Package upgrades check **actually referenced** components and wired data, config, ports, and operations for compatibility and newly added required fields without defaults; changes to unwired fields pass, and structural checks do not guarantee behavioral compatibility if semantics or defaults change |
| Bidirectional MCP integration | Call third-party MCP tools inbound; publish analysis-agent and read-only ops-diagnosis MCP services outbound | Inbound servers are registered in System settings with encrypted/masked headers and fail the whole run on tool-name collisions; outbound services use stateless Streamable HTTP authenticated by API Key or sign-in token |

Component authors can set the optional `group` field on each entry in a package’s `components.json` or under `declaration` in an individual component’s `component.json`. For example, `"group": "Geography"` groups the component under “Geography” in the catalogue and makes it searchable by that label. Built-in keys such as `chart` use the interface language. Custom labels appear as written. Components without a group appear under “Other”.

## Deployment Topology and Technology Stack

### Deployment Topology and Current Status

Multi-architecture (`amd64` / `arm64`) container images and single-host Docker Compose orchestration are provided by default (application images come from `ghcr.io/ontomato-ai` by default, with private registries and offline loading supported):

- **Database layout and exposed ports**: the default stack runs a single `PostgreSQL 18` (with `pgvector`) instance shared under one database login but separated into distinct databases or schemas (the ontology service uses its own database; the workbench, Agent Runtime, and optional Praxis each use separate schemas in the main database), with no cross-table reads between services. Only the `gateway` HTTP port is published externally; `postgres` binds only to the host loopback address (`127.0.0.1`) by default for local maintenance, while all other services communicate over a private container network.
- **Single-host and multi-instance status**: public delivery centers on single-host Docker Compose, with no official Kubernetes / Helm cluster orchestration yet; multiple independent instances can run on the same host with separate directories, project names, and ports. The default Compose stack fixes the database host to internal `postgres`; connecting to an external high-availability PostgreSQL cluster requires adjusting the orchestration and connection configuration. If the ontology service is deployed with multiple replicas, all replicas must share the same sign-in RSA private key for consistent token verification; additionally, redirect SSO initiation state for external identity plugins is currently stored in the initiating instance's process memory, so both initiation and callback must land on the same instance or the state will be lost (multi-replica deployments require session affinity so a user's redirect login always hits the same instance). **The Agent Runtime is currently a single-instance architecture** (constrained by database session-level exclusive locks, in-memory delegation root credentials, and a local persistent volume). Production backups must protect the databases, persistent data volumes, and `.env` (containing the authentication salt and encryption keys) together.

### Technology Stack

| Layer | Primary components |
| --- | --- |
| Frontend | Vue 3, TypeScript, Vite, Pinia, Vue Router, Vue I18n, Element Plus, ECharts |
| Gateway & platform services | Nginx 1.27; Node.js 24 + TypeScript + Express (Workbench Service, Praxis); Java 21 + Spring Boot 3.5 + JDBC + Sa-Token + Fastjson2 (Ontology Service); Playwright / Chromium and Python 3.10 (workbench report rendering helper) |
| Agent Runtime | Node.js 24, TypeScript, Express, Python 3.10 (NumPy, Pandas, SymPy, etc.), Pi / Codex execution engine, `nsjail` + `seccomp` |
| Storage & model integration | PostgreSQL 18 + `pgvector`; local persistent volumes; LiteLLM-based unified model registry and gateway (supporting OpenAI Chat Completions, OpenAI Responses, Anthropic Messages, Google Gemini protocols, and compatible embedding APIs) |
