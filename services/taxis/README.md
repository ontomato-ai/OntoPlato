# Taxis

The Taxis team owns this independent organization service. A private caller submits versioned work commands and reads authorized projections. Taxis owns goals, plans, assignments, deliverable revisions, acceptance decisions and follow-up. External runtimes own their runs. Retire the service after a successor has taken over active obligations, confirmed external effects and preserved the decision history.

## Local Docker

Run from this directory with Docker Compose v2 and OpenSSL.

- `sh local.sh up` builds the Node 24 service, starts PostgreSQL 16, migrates the local domain and listens on loopback port 18710. Override TAXIS_PORT in the local .env when needed.
- `sh local.sh check` runs strict type checking and the Vitest suites in a container. Each suite provisions and drops a fresh, randomly named test domain in the Compose database. The three required adapter cases are checked individually in the JSON result. Test adapters provide deterministic results on the runner.
- `sh local.sh down` stops the local stack and preserves its database volume.

First use generates local credentials in the ignored .env file. Keep that file with the database volume. The one-shot migration container uses the database owner. The running service uses the scoped runtime role. The separate reader can select only the published Taxis views. Each deployment serves one configured domain, with an isolated schema and database roles.

## Private contract

`GET /health` checks database readiness. The versioned routes require a trusted service caller with the local bridge bearer key and `X-Taxis-Domain`. For project operations the caller must supply the verified member ID in `X-Taxis-Actor`. These headers are a service-to-service trust boundary. Give the caller a trusted host and keep the bridge key out of browsers. The development listener binds to loopback. The service rejects preview contexts.

| Route | Result |
| --- | --- |
| GET /v1/catalogue | Contract version, JSON Schemas for public command payloads, available readers, view fields and attribute-free relationships. Merge only the managed definitions into the domain catalogue. |
| GET /v1/projects | Projects visible to the current member, including current revision. |
| GET /v1/projects/:projectId/:reader | Project revision and rows. Readers include GoalProgress, PlanImpact, MyAssignments, WorkReadiness, ReviewQueue, DecisionHistory, CoordinationQueue and CoordinationItems. |
| POST /v1/commands | A committed command receipt. Include schemaVersion 1, a new UUID commandId, commandName and payload. Include projectId and expectedRevision after creation. Retry a lost response with the identical envelope and actor. |

Start with CreateProject. Declare members, an objective and a unique projectKey. The creator holds the owner role. A PM saves a complete draft through SavePlanDraft, proposes its draftId and draftRevision, then the owner approves its planId and contentDigest. The full HTTP journey in [the integration test](backend/test/http-journey.test.ts) includes feedback, rework, review, delegation and close. An operation with a stale revision returns 409. Re-read the project and explicitly reconsider the change. An unavailable member or operation returns 403. Check the response code before displaying a result.

A task has one assignee and one independent reviewer. An input slot refers to a producer and item or a versioned evidence key. Each item has a single approved purpose. A replacement plan declares inherit, withdraw or replace for every previous work key. Inheritance requires an unchanged contract and inherited producers. Replacing a producer requires reconsidering its consumers. Newly introduced tasks use fresh keys.

## Agent gateway

Set TAXIS_EXECUTORS to a JSON object keyed by adapter name in the service environment. Each value supplies a trusted gateway url and token. Bind an agent to an existing member with SetRuntimeBinding. An unbound member performs work manually. RequestPlan queues a planning request for the PM. The reviewer may use automatic rework up to the approved contract limit.

The gateway accepts POST /runs with a stable Idempotency-Key and the job defined in [worker.ts](backend/src/worker.ts). It returns state running with a ref, succeeded with a typed result, or failed with a reason. GET /runs/:ref must report the same operation. Gateways must deduplicate repeated submissions by operation key, including after a lost HTTP response. Supply a new gateway binding only through trusted operator configuration. Provider-specific authentication and session adaptation belong in that gateway.

Runtime inputs and outcomes use [contracts.ts](backend/src/contracts.ts). A plan result is a draft. Work yields a controlled content reference and digest. A review applies only to its assigned revision. A database-backed worker polls accepted runs, recovers expired leases and tracks uncertain effects. A local revocation stops downstream authorization. Check external effects with the owning system before issuing replacements.

## Integration backlog

- **Deferred by the developer** — implement the Java Taxis NativeActionExecutor and domain registration. The platform must supply an authenticated subject, Action admission and object scope, isolate previews, bind approved operation names, respect read-only database access and translate errors. Review the contract and impact before editing an existing platform component.
- Register domain-specific read functions, MetricViews, row/column grants, attachment access and the authorized command bridge. The catalogue describes the private service side. Verify an independent application author can assemble OPC on an empty domain after capability installation.
- Verify provider gateways and real agent identities against each target runtime. Connect Praxis through a workflow adapter with a verified business target, version and decision. Confirm channel delivery and identity mapping before enabling IM. The local tests exercise controlled adapters.
- Extend first-release limits as needed: multi-project goal sharing, richer agent follow-up and cancellation, automatic recurring schedules, scoped exceptions and provider-specific reconciliation. Periods and evidence in the current service are registered explicitly; reservations report authoritative receipts.
