# Taxis

The Taxis team owns this independent organization service. A private caller submits versioned work commands and reads authorized projections. Taxis owns goals, plans, assignments, deliverable revisions, acceptance decisions and follow-up. External runtimes own their runs. Retire the service after a successor has taken over active obligations, confirmed external effects and preserved the decision history.

## Local Docker

Run from this directory with Docker Compose v2 and OpenSSL.

- `sh local.sh up` builds the Node 24 service, starts PostgreSQL 16, migrates the local domain and listens on loopback port 18710. Override TAXIS_PORT in the local .env when needed.
- `sh local.sh check` runs strict type checking and the Vitest suites in a container. Each suite provisions and drops a fresh, randomly named test domain in the Compose database. The mandatory adapter and autonomous workflow cases are checked individually in the JSON result. Test adapters provide deterministic results on the runner.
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

Runtime inputs and outcomes use [contracts.ts](backend/src/contracts.ts). A manual planning request returns a draft. An autonomous planning request follows the current project policy. Work yields a controlled content reference and digest. A review applies only to its assigned revision. A database-backed worker polls accepted runs, recovers expired leases and tracks uncertain effects. A local revocation stops downstream authorization. Check external effects with the owning system before issuing replacements.

## Autonomous projects

1. Create members with `CreateProject`. Bind a PM, workers and reviewers with `SetRuntimeBinding`. A planning actor needs the project PM role and a configured executor.
2. Use `SetMemberProfile` as the owner to provide an actor's skills, availability, load percentage and concurrent assignment capacity. A draft can omit the assignee if it specifies `requiredSkills`. Taxis ranks qualified candidates by declared load and occupied capacity, then checks live capacity again before dispatch. An explicit reviewer is required. Supply `criteria` to tell the reviewer what to verify.
3. Enable supervision as owner with `SetAutonomy`. For example, a command payload of `{"enabled":true,"pm":"pm","instruction":"Plan and deliver the report","initialTaskLimit":3,"additionalTaskLimit":1,"allowReassign":true}` starts planning for a new project. When an active plan exists the PM reviews current progress instead. Set `enabled` to false with the same PM and instruction to revoke the grant.
4. Inspect `Autonomy`, `MemberProfiles`, `ExecutionQueue`, `PlanImpact`, `CoordinationQueue` and `DecisionHistory` with an owner or PM identity. Use the latest project revision when issuing commands. The owner decides proposed plans outside the delegated scope and closes the project when the goal is satisfied.

A policy ID fences old PM runs. Automatic plan approval defaults to zero tasks. The initial task limit applies to the first plan. The additional task allowance is cumulative per grant and only covers additions retaining every approved contract. Replacement, removal and changes to acceptance rules require owner approval. Delegated reassignment requires explicit permission, an active assignment with required skills, and an available, qualified replacement. Messages are enabled by default. Only the owner can change the goal, the policy or the runtime bindings. Project-level autonomy starts disabled.

Goal risk, assignment timers, changed facts, blockers, exhausted rework and member feedback can wake the PM. A `steer` response can wait, ask, reassign, request planning or escalate. Each grant permits 30 autonomous planning and steering calls by default. Renew the policy after reviewing an exhausted budget. The deadline risk window defaults to one day. Delivery and deadline goals are evaluated on progress, with explicit period evaluation for recurring goals.

Use `AskMember` with the active assignment, round, recipient, topic and message. `ReplyMessage` addresses a pending message ID. A reply with `needsReply` continues the thread. A bound recipient gets a `message` run. A final answer resumes the requesting work agent with its conversation. The `Messages` reader is participant-scoped. Taxis escalates long automated conversations for human attention. If a work agent reports a blocker, resolving its issue resumes that assignment with the resolution, provided it is still active and its inputs are valid.

Submit inline text as `content` (up to 64,000 characters per item) for managed storage and a server-generated digest. The author can read `MyDeliverables`, the designated reviewer gets the submitted body, and downstream workers receive only their bound inputs. External references with a digest remain available for gateway-managed storage. See `GET /v1/catalogue` for all command and result schemas.

## Hermes API Server

Set a profile in `TAXIS_EXECUTORS` with `protocol` set to `hermes`, the server origin as `url`, a server-side `token` and an `agents` object keyed by the allowed `agentRef` values. Each entry provides role-specific `instructions` and optionally a server-configured `model` alias. The adapter submits the job and a result schema to `POST /v1/runs`, polls the returned run ID and requests `/stop` on revocation. Profiles with the default gateway protocol keep using `/runs`.

When admission is uncertain, Hermes submissions are held for reconciliation. Use `ExecutionQueue` to inspect the run and stop outcome. `RetryExecution` requires the owner, execution ID and reason. With a known, uncertain run it resumes polling. After a failure or a lost admission receipt, verify external effects before setting `confirmedNoEffect` to true. Resolve related issues explicitly after reconciliation. A stop receipt alone cannot establish which effects already occurred.

## Integration backlog

- **Deferred by the developer** — implement the Java Taxis NativeActionExecutor and domain registration. The platform must supply an authenticated subject, Action admission and object scope, isolate previews, bind approved operation names, respect read-only database access and translate errors. Review the contract and impact before editing an existing platform component.
- Register domain-specific read functions, MetricViews, row/column grants, attachment access and the authorized command bridge. The catalogue describes the private service side. Verify an independent application author can assemble OPC on an empty domain after capability installation.
- Verify configured provider identities and live model quality for each deployment. Connect Praxis through a workflow adapter with a verified business target, version and decision. Confirm channel delivery and identity mapping before enabling IM. The local tests exercise controlled adapters.
- Extend first-release limits as needed: multi-project goal sharing, automatic recurring schedules, scoped exceptions and provider-specific reconciliation. Periods and evidence in the current service are registered explicitly; reservations report authoritative receipts.
